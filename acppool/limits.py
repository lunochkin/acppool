"""A plan's usage limits, read from wherever an agent reports them and put in one shape.

Each reading is a `Limit` per window (`five_hour`, `seven_day`, `seven_day_opus`, ...): the share used, when the window
resets and when that was seen. Sources:

- `agents(path)`: what the supervisor kept from its Claude agents' turns (`Config.rates`, `ratelimits.json`).
- `statusline(path)`: a saved copy of the input Claude Code passes a status-line script (its `rate_limits`).
- `codex()`: the ChatGPT plan's Codex limits, asked of `codex app-server` (codex-acp does not pass them on).

`current(...)` merges readings of one plan: per window, the latest, and none for a window that has reset since.
A source that is missing, unreadable or in an unknown shape gives no reading rather than an error.
"""

from __future__ import annotations

import datetime
import json
import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

CODEX_WINDOWS = {300: "five_hour", 10080: "seven_day"}  # Codex's windows by length in minutes, named as Claude's


@dataclass(frozen=True)
class Limit:
    window: str
    pct: float  # 0-100, may pass 100
    resets: int  # epoch seconds; 0 when not reported
    seen: float  # epoch seconds
    source: str
    status: str = ""  # allowed, allowed_warning or rejected, where the source says

    def expired(self, now: float | None = None) -> bool:
        return bool(self.resets) and self.resets <= (time.time() if now is None else now)


def _number(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _epoch(x) -> int:
    """A reset time as epoch seconds, from seconds, milliseconds or an ISO string; 0 if none."""
    if (n := _number(x)) is not None:
        return int(n / 1000 if n > 1e12 else n) if n > 0 else 0
    if isinstance(x, str) and x:
        try:
            return int(datetime.datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return 0
    return 0


def _seen(x, fallback: float) -> float:
    if isinstance(x, str):
        try:
            return datetime.datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    return fallback


def _json(path: Path) -> tuple[dict, float]:
    try:
        data, mtime = json.loads(Path(path).read_text()), os.stat(path).st_mtime
    except (OSError, ValueError):
        return {}, 0.0
    return (data, mtime) if isinstance(data, dict) else ({}, 0.0)


def _add(out: dict[str, Limit], limit: Limit) -> None:
    if limit.window not in out or limit.seen > out[limit.window].seen:
        out[limit.window] = limit


def from_claude(report: dict, seen: float, source: str = "agents") -> dict[str, Limit]:
    """One rate-limit report of the Claude Agent SDK (`SDKRateLimitInfo`): its own window and, in `unifiedWindows`,
    every window it names. Utilization is a fraction."""
    out: dict[str, Limit] = {}
    if not isinstance(report, dict):
        return out
    seen = _seen(report.get("at"), seen)
    windows = report.get("unifiedWindows") if isinstance(report.get("unifiedWindows"), dict) else {}
    own = report.get("rateLimitType")
    if isinstance(own, str) and _number(report.get("utilization")) is not None:
        windows = {**windows, own: report}
    for name, w in windows.items():
        u = _number(w.get("utilization")) if isinstance(w, dict) else None
        if isinstance(name, str) and u is not None:
            status = w.get("status") or (report.get("status") if name == own else "") or ""
            _add(out, Limit(name, round(u * 100, 1), _epoch(w.get("resetsAt")), seen, source, status))
    return out


def agents(path: Path) -> dict[str, Limit]:
    """The windows the supervisor's agents last reported (its `Config.rates` file)."""
    data, mtime = _json(path)
    out: dict[str, Limit] = {}
    for report in data.values():
        for limit in from_claude(report, mtime).values():
            _add(out, limit)
    return out


def statusline(path: Path) -> dict[str, Limit]:
    """The windows in a saved status-line input (`rate_limits.<window>.used_percentage`, `.resets_at`), seen when the
    file was last written."""
    data, mtime = _json(path)
    rl = data.get("rate_limits")
    out: dict[str, Limit] = {}
    for name, w in (rl.items() if isinstance(rl, dict) else ()):
        pct = _number(w.get("used_percentage")) if isinstance(w, dict) else None
        if isinstance(name, str) and pct is not None:
            out[name] = Limit(name, pct, _epoch(w.get("resets_at")), mtime, "statusline")
    return out


def from_codex(rate_limits: dict, seen: float) -> dict[str, Limit]:
    """Codex's `rateLimits` (its primary and secondary windows), named as Claude's windows are."""
    out: dict[str, Limit] = {}
    for w in (rate_limits.get("primary"), rate_limits.get("secondary")) if isinstance(rate_limits, dict) else ():
        pct = _number(w.get("usedPercent")) if isinstance(w, dict) else None
        mins = w.get("windowDurationMins") if isinstance(w, dict) else None
        if pct is None or not isinstance(mins, int):
            continue
        name = CODEX_WINDOWS.get(mins, f"{mins}m")
        _add(out, Limit(name, pct, _epoch(w.get("resetsAt")), seen, "codex"))
    return out


def codex(command: list[str] | None = None, timeout: float = 20) -> dict[str, Limit]:
    """Ask `codex app-server` for the plan's limits now. It starts a Codex process: call it to sample, not per page."""
    try:
        p = subprocess.Popen(command or ["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return {}
    replies: queue.Queue = queue.Queue()

    def read() -> None:  # a thread: select on the pipe would miss lines already in the reader's buffer
        for line in p.stdout:
            replies.put(line)
        replies.put(None)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        for msg in ({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "acppool", "version": "0"}}},
                    {"method": "initialized"}, {"id": 2, "method": "account/rateLimits/read"}):
            p.stdin.write(json.dumps(msg) + "\n")
        p.stdin.flush()
        end = time.time() + timeout
        while (left := end - time.time()) > 0:
            line = replies.get(timeout=left)
            if line is None:
                break
            m = json.loads(line)
            if isinstance(m, dict) and m.get("id") == 2:
                return from_codex((m.get("result") or {}).get("rateLimits") or {}, time.time())
    except (OSError, ValueError, queue.Empty):
        pass
    finally:
        p.kill()
        p.wait()
        reader.join(1)  # the pipe is at its end now
        for pipe in (p.stdin, p.stdout):
            try:
                pipe.close()
            except OSError:
                pass
    return {}


def current(*readings: dict[str, Limit], now: float | None = None) -> dict[str, Limit]:
    """One plan's limits from several readings: per window the latest seen, leaving out a window that has reset since
    (its share then is not known)."""
    out: dict[str, Limit] = {}
    for reading in readings:
        for limit in reading.values():
            if not limit.expired(now):
                _add(out, limit)
    return out
