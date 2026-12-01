"""A plan's usage limits, read from wherever an agent reports them and put in one shape.

Each reading is a `Limit` per window (`five_hour`, `seven_day`, `seven_day_opus`, ...): the share used, when the window
resets and when that was seen. Sources:

- `agents(path)`: what the supervisor kept from its Claude agents' turns (`Config.rates`, `ratelimits.json`).
- `statusline(path)`: a saved copy of the input Claude Code passes a status-line script (its `rate_limits`).
- `codex()`: the ChatGPT plan's Codex limits, asked of `codex app-server` (codex-acp does not pass them on).
- `grok()`: the Grok plan's weekly limit, asked of `grok usage --json`.

`current(...)` merges readings of one plan: per window, the latest, and none for a window that has reset since.
`row` and `keep` build a history of readings, and `forecast` projects a window to its reset from it.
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
    unified = report.get("unifiedWindows")
    windows: dict = unified if isinstance(unified, dict) else {}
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
        if not isinstance(w, dict):
            continue
        pct, mins = _number(w.get("usedPercent")), w.get("windowDurationMins")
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
    stdin, stdout = p.stdin, p.stdout
    assert stdin and stdout  # both are pipes
    replies: queue.Queue = queue.Queue()

    def read() -> None:  # a thread: select on the pipe would miss lines already in the reader's buffer
        for line in stdout:
            replies.put(line)
        replies.put(None)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        for msg in ({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "acppool", "version": "0"}}},
                    {"method": "initialized"}, {"id": 2, "method": "account/rateLimits/read"}):
            stdin.write(json.dumps(msg) + "\n")
        stdin.flush()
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
        for pipe in (stdin, stdout):
            try:
                pipe.close()
            except OSError:
                pass
    return {}


def from_grok(report: dict, seen: float) -> dict[str, Limit]:
    """Grok's `usage --json`: one weekly window, its share (`usedPercent`) and when it resets."""
    if not isinstance(report, dict) or report.get("status") not in (None, "ok"):
        return {}
    pct = _number(report.get("usedPercent"))
    if pct is None or report.get("period") != "weekly":
        return {}
    return {"seven_day": Limit("seven_day", round(pct, 1), _epoch(report.get("resetsAt")), seen, "grok")}


def grok(command: list[str] | None = None, timeout: float = 20) -> dict[str, Limit]:
    """Ask `grok usage --json` for the plan's weekly limit. It starts the CLI: call it to sample, not per page."""
    if command is None:
        from acppool.grok import exe
        found = exe()
        if not found:
            return {}
        command = [found, "usage", "--json"]
    try:
        p = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return {}
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        return {}
    if p.returncode != 0 or not (out or "").strip():
        return {}
    try:
        data = json.loads(out)
    except ValueError:
        return {}
    return from_grok(data, time.time()) if isinstance(data, dict) else {}


def current(*readings: dict[str, Limit], now: float | None = None) -> dict[str, Limit]:
    """One plan's limits from several readings: per window the latest seen, leaving out a window that has reset since
    (its share then is not known)."""
    out: dict[str, Limit] = {}
    for reading in readings:
        for limit in reading.values():
            if not limit.expired(now):
                _add(out, limit)
    return out


# The history a forecast reads: rows of {"t": epoch seconds, <window>: [pct, resets], ...}, oldest first, kept by the
# app wherever it likes. `row` makes one from a reading and `keep` says whether it is worth adding.

WINDOW_HOURS = {"five_hour": 5, "seven_day": 7 * 24, "seven_day_opus": 7 * 24, "seven_day_sonnet": 7 * 24}
DRIFT = 15 * 60  # seconds a reported reset may move and still be the same window: Codex's moves with every reading


def hours(window: str) -> float | None:
    """How long a window runs, by its name (Codex's other windows are named by their minutes, `90m`)."""
    if window in WINDOW_HOURS:
        return WINDOW_HOURS[window]
    if window.endswith("m") and window[:-1].isdigit():
        return int(window[:-1]) / 60
    return None


def row(limits: dict[str, Limit]) -> dict:
    """A history row of one plan's limits, stamped with when the newest was seen; empty with no limits."""
    if not limits:
        return {}
    return {"t": int(max(v.seen for v in limits.values())), **{k: [v.pct, v.resets] for k, v in limits.items()}}


def keep(new: dict, last: dict | None, every: float = 3600) -> bool:
    """Whether a row adds to the history: it is later than the last, and a share moved, a window came or went,
    a reset moved more than `DRIFT`, or `every` seconds have passed."""
    if not new:
        return False
    if not last:
        return True
    if new["t"] <= last.get("t", 0):
        return False
    if new["t"] - last["t"] >= every:
        return True
    a, b = ({k: v for k, v in r.items() if k != "t" and isinstance(v, list)} for r in (new, last))
    return a.keys() != b.keys() or any(a[k][0] != b[k][0] or abs((a[k][1] or 0) - (b[k][1] or 0)) > DRIFT for k in a)


def forecast(window: str, pct: float | None, resets: int, history: list[dict], now: float | None = None) -> dict:
    """Where a window's share lands at its reset: at the window's average pace (from 0 at its start) and, with 3 hours
    or more of samples in the last 24, at their pace. Each pace: `rate` (%/h), `atReset` (%, capped at 999) and `full`
    (epoch seconds when 100% is reached, else None). `points` are the window's samples, [t, pct]; a sample belongs to
    the window by its time, so a reset that drifts between readings keeps them together."""
    now = time.time() if now is None else now
    span = hours(window)
    if not span or not resets or pct is None:
        return {}
    start = resets - span * 3600
    points = [[h["t"], h[window][0]] for h in history
              if isinstance(h.get(window), list) and h[window][0] is not None and start <= h["t"] <= now
              and abs((h[window][1] or resets) - resets) < span * 1800]
    left = max(0.0, (resets - now) / 3600)

    def pace(rate: float) -> dict:
        end = pct + rate * left
        full = now if pct >= 100 else now + (100 - pct) / rate * 3600 if rate > 0 and end >= 100 else None
        return {"rate": round(rate, 2), "atReset": round(min(end, 999), 1), "full": int(full) if full else None}

    out = {"start": int(start), "resets": resets, "now": int(now), "points": points,
           "window": pace(pct / max((now - start) / 3600, 1))}
    recent = [p for p in points if p[0] >= now - 24 * 3600]
    if recent and now - recent[0][0] >= 3 * 3600:
        out["day"] = pace(max(0.0, (pct - recent[0][1]) / ((now - recent[0][0]) / 3600)))
    return out
