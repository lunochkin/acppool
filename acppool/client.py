"""An app's side of the supervisor (`acppool.supervisor`): commands go over its socket, and what it knows is read
from the files it keeps, so a reader never waits on it."""

import json
import re
import socket
from pathlib import Path
from typing import Callable

from acppool.sessions import unwrapped

OPS = {"status", "start", "prompt", "steer", "cancel", "answer", "reset", "reserve", "resume", "chrome", "settings", "stop"}


def call(path: Path, op: str, timeout: float = 180, *, before_reset: Callable[[], None] | None = None,
         while_idle: Callable[[], None] | None = None, **args) -> dict:
    """One command to the supervisor. For reset, before_reset runs locally while the idle agent is reserved.
    Returning commits the session switch. reserve runs while_idle under the same reservation without switching.
    Raising closes the connection and releases the worker."""
    if op not in OPS:
        raise ValueError(f"unknown op {op}")
    if before_reset is not None and op != "reset":
        raise ValueError("before_reset requires reset")
    if (op == "reserve") != (while_idle is not None):
        raise ValueError("reserve requires a while_idle callback")
    callback = while_idle or before_reset
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
    except OSError as e:
        s.close()
        if isinstance(e, (FileNotFoundError, ConnectionRefusedError)):
            raise RuntimeError("the agents' supervisor is not running") from None
        raise
    with s, s.makefile("rwb") as f:
        f.write((json.dumps({"op": "reserved_reset" if before_reset is not None else op, **args}) + "\n").encode())
        f.flush()
        line = f.readline()
        if callback is not None and line and json.loads(line).get("reserved"):
            callback()  # an exception closes this connection and releases the reservation
            f.write(b'{"commit":true}\n')
            f.flush()
            line = f.readline()
    if not line:
        raise RuntimeError("the agents' supervisor closed the connection")
    reply = json.loads(line)
    if not reply.get("ok"):
        raise RuntimeError(reply.get("error") or "failed")
    return reply


def agents(path: Path) -> dict[str, dict]:
    """The agents as the supervisor's status gives them. The file also keeps each one's environment, for the
    supervisor's next start; it may hold secrets, so it is left out here, where an app passes the record on to its page."""
    try:
        known = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return {name: {k: v for k, v in a.items() if k != "env"} for name, a in known.items()}


def events(logs: Path, name: str, offset: int = 0) -> tuple[list[dict], int]:
    """The agent's events from a byte offset on, and the offset to read from next time."""
    f = logs / f"{name}.jsonl"
    if not f.exists():
        return [], 0
    with f.open("rb") as fh:
        fh.seek(offset)
        data = fh.read()
    end = data.rfind(b"\n") + 1  # a line still being written waits for the next read
    out = []
    for line in data[:end].splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out, offset + end


TAIL = 65536  # the bytes of an event log its latest step is looked for in


def last_words(logs: Path, name: str) -> str:
    """What the agent said last, whole: the words its latest turn ended on."""
    f = logs / f"{name}.jsonl"
    if not f.exists():
        return ""
    with f.open("rb") as fh:
        fh.seek(max(0, f.stat().st_size - TAIL))
        lines = fh.read().splitlines()
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("kind") == "message" and e.get("text", "").strip():
            return e["text"].strip()
        if e.get("kind") in ("prompt", "session"):
            return ""
    return ""


def last_step(logs: Path, name: str) -> dict | None:
    """What the agent did last, from the end of its event log: a tool it ran, or the words it said."""
    f = logs / f"{name}.jsonl"
    if not f.exists():
        return None
    with f.open("rb") as fh:
        fh.seek(max(0, f.stat().st_size - TAIL))
        lines = fh.read().splitlines()
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("kind") == "tool":
            return {"kind": "tool", "text": tool_line(e), "at": e["at"]}
        if e.get("kind") == "message" and e.get("text", "").strip():
            return {"kind": "say", "text": e["text"].strip().split("\n")[0], "at": e["at"]}
    return None


def tool_line(e: dict) -> str:
    """A tool event as one line: its name and its title, the title alone when it repeats the name."""
    name, title = e.get("name") or "tool", (e.get("title") or "").strip()
    return name if title in ("", name) else f"{name}: {title}"


def _clip(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[:n] + "…"


SYS = ("crashed", "failed", "interrupted", "resumed", "cancel")  # what befalls an agent, as its log names it


def steps(events: list[dict]) -> list[dict]:
    """A log's events as compact steps, each one line, in `last_step`'s kinds: what the agent was sent (human), what it
    says, the tools it runs and what they gave back (result, error), and what befell it (sys)."""
    out = []
    for e in events:
        k, at = e.get("kind"), e.get("at", "")
        if k == "prompt":
            out.append({"kind": "human", "text": _clip(e.get("text", ""), 400), "at": at})
        elif k == "message" and e.get("text", "").strip():
            out.append({"kind": "say", "text": _clip(e["text"], 600), "at": at})
        elif k == "tool":
            out.append({"kind": "tool", "text": _clip(tool_line(e), 260), "at": at})
        elif k == "tool_done" and (text := _clip(unwrapped(e.get("output") or ""), 200)):
            out.append({"kind": "error" if e.get("status") == "failed" else "result", "text": text, "at": at})
        elif k == "permission":
            out.append({"kind": "sys", "text": f"asks permission: {e.get('tool') or ''}".strip(": "), "at": at})
        elif k in SYS:
            out.append({"kind": "sys", "text": k, "at": at})
    return out
