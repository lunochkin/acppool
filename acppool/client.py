"""An app's side of the supervisor (`acppool.supervisor`): commands go over its socket, and what it knows is read
from the files it keeps, so a reader never waits on it."""

import json
import socket
from pathlib import Path

OPS = {"status", "start", "prompt", "steer", "cancel", "answer", "reset", "resume", "chrome", "stop"}


def call(path: Path, op: str, timeout: float = 180, **args) -> dict:
    """One command to the supervisor; its answer, or a RuntimeError with its reason."""
    if op not in OPS:
        raise ValueError(f"unknown op {op}")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
    except (FileNotFoundError, ConnectionRefusedError):
        raise RuntimeError("the agents' supervisor is not running") from None
    with s, s.makefile("rwb") as f:
        f.write((json.dumps({"op": op, **args}) + "\n").encode())
        f.flush()
        line = f.readline()
    if not line:
        raise RuntimeError("the agents' supervisor closed the connection")
    reply = json.loads(line)
    if not reply.get("ok"):
        raise RuntimeError(reply.get("error") or "failed")
    return reply


def agents(path: Path) -> dict[str, dict]:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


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
            return {"kind": "tool", "text": f"{e.get('name') or 'tool'}: {e.get('title') or ''}".strip(": "), "at": e["at"]}
        if e.get("kind") == "message" and e.get("text", "").strip():
            return {"kind": "say", "text": e["text"].strip().split("\n")[0], "at": e["at"]}
    return None
