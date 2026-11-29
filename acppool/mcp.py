"""The pool's tools for its agents, as an MCP server over stdio: `ask` the human, and `wait` on a run in the background.
An ACP agent starts the server itself, from the command line its session was opened with (`Config.servers`), so it
runs in a process of its own: it reaches the pool through a store every process can open (`SqliteStore`), and knows
the agent it serves from an environment variable. An app adds its own tools beside these, in one server:

    serve(app_tools + pool_tools(store), "app", me_var="APP_AGENT")

Alone, for an app with no tools of its own:

    python3 -m acppool.mcp --store <pool.db> [--table pool]
"""

import argparse
import contextlib
import io
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from acppool import pool
from acppool.pool import SqliteStore, Store

def server(name: str, script: Path, env: dict[str, str], passed: tuple[str, ...] = ("HOME", "PATH")) -> dict:
    """An MCP server as `Config.servers` gives it: a Python script, the agent starts with these variables and those
    passed from the supervisor's environment."""
    env = env | {k: os.environ[k] for k in passed if k in os.environ}
    return {"name": name, "command": sys.executable, "args": [str(script)], "env": [{"name": k, "value": v} for k, v in env.items()]}


LIST = {"type": "array", "items": {"type": "string"}}


@dataclass
class Tool:
    """One tool: its handler takes the agent's name and the call's arguments, and returns the text the agent reads; a
    ValueError or a KeyError is a refusal the agent reads as an error."""
    name: str
    description: str
    schema: dict
    handler: Callable[[str, dict], str]

    def listed(self) -> dict:
        return {"name": self.name, "description": self.description, "inputSchema": self.schema}


def _letter(rec) -> str | None:
    return (rec or "").strip().strip("()").upper() or None


def questions(a: dict) -> tuple[str, list[str], str | None, list[dict]]:
    """An ask's arguments, checked: its text, options and recommended letter, and with `questions` the several asked
    together, each {text, options, recommend}; one of them alone is asked as one."""
    text, options, recommend = (a.get("question") or "").strip(), list(a.get("options") or []), _letter(a.get("recommend"))
    parts: list[dict[str, Any]] = [{"text": (p.get("question") or "").strip(), "options": list(p.get("options") or []),
              "recommend": _letter(p.get("recommend"))} for p in a.get("questions") or []]
    for n, (opts, rec) in enumerate([(options, recommend)] + [(p["options"], p["recommend"]) for p in parts]):
        if rec and not (len(rec) == 1 and 0 <= ord(rec) - 65 < len(opts)):
            where = "recommend" if n == 0 else f"question {n}'s recommend"
            raise ValueError(f"{where} {rec}: give the letter of one of its {len(opts)} options")
    if any(not p["text"] for p in parts):
        raise ValueError("each of the questions needs its question")
    if parts and options:
        raise ValueError("give the options under each of the questions, not beside them")
    if len(parts) == 1:
        p = parts.pop()
        text, options, recommend = "\n\n".join(x for x in (text, p["text"]) if x), p["options"], p["recommend"]
    if not text and not parts:
        raise ValueError("ask what? Give the question")
    return text, options, recommend, parts


ASK = ("Ask the human: a decision, or something only they can do. Put the context in the question and each choice in "
       "its own option, and recommend one when you have a view. Several questions go in one call, under `questions`: "
       "the human answers them together, so ask everything you need at once. Then end your turn: the answers come as "
       "your next message.")
ASK_SCHEMA = {"type": "object", "properties": {
    "question": {"type": "string", "description": "the question; with `questions`, the context they share"},
    "options": LIST, "recommend": {"type": "string", "description": "the letter of the option you recommend: A, B, …"},
    "questions": {"type": "array", "description": "several questions, answered together; then leave `options` out",
                  "items": {"type": "object", "properties": {
                      "question": {"type": "string"}, "options": LIST,
                      "recommend": {"type": "string", "description": "the letter of the option you recommend"}},
                      "required": ["question"]}}},
    "required": ["question"]}
WAIT = ("End your turn on a run you started in the background (longer than a few minutes): you are woken when its "
        "process ends, with the end of its output. Call it with the run's pid, then end your turn. Never plan to check "
        "back later yourself: once your turn ends, only the pool wakes you.")
WAIT_SCHEMA = {"type": "object", "properties": {
    "pid": {"type": "integer", "description": "the run's process id (`echo $!` after starting it with `nohup … &`)"},
    "what": {"type": "string", "description": "what the run does, a few words, shown to the human"},
    "output": {"type": "string", "description": "the file its output goes to; its last lines come with the wake-up"}},
    "required": ["pid", "what"]}


def pool_tools(store: Store, on_ask: Callable[[str, dict], None] | None = None,
               on_wait: Callable[[str, dict], None] | None = None) -> list[Tool]:
    """`ask` and `wait`, writing the agent's question and the run it waits on to the pool, where the push reads them.
    on_ask and on_wait are told of each, with what was stored, for the app to record."""

    def ask(me: str, a: dict) -> str:
        text, options, recommend, parts = questions(a)
        pool.ask(store, me, text, options, recommend, parts)
        if on_ask:
            on_ask(me, {"text": text, "options": options, "recommend": recommend, "parts": parts})
        return "Asked. End your turn now: the answer comes as your next message."

    def wait(me: str, a: dict) -> str:
        try:
            pid = int(a["pid"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("give the run's process id, as `pid`") from None
        what, output = (a.get("what") or "").strip() or f"process {pid}", a.get("output") or ""
        pool.wait(store, me, pid, what, output)
        if on_wait:
            on_wait(me, {"pid": pid, "what": what, "output": output})
        return f"You are woken when process {pid} ends, with the end of its output. End your turn now."

    return [Tool("ask", ASK, ASK_SCHEMA, ask), Tool("wait", WAIT, WAIT_SCHEMA, wait)]


def call(tool: Tool, me: str, args: dict) -> tuple[bool, str]:
    """A tool run, whatever it prints captured into its answer: the server's stdout is the protocol's."""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            said = tool.handler(me, args)
        return True, "\n".join(x for x in (buf.getvalue().strip(), (said or "").strip()) if x) or "ok"
    except ValueError as e:
        return False, (buf.getvalue() + str(e)).strip()
    except KeyError as e:
        return False, (buf.getvalue() + f"missing the argument {e}").strip()


def serve(tools: list[Tool], name: str, me_var: str = "ACPPOOL_AGENT", instructions: str = "",
          stdin=None, stdout=None) -> None:
    """The MCP server, until its input ends: one JSON-RPC message a line, in and out."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    me, by = os.environ.get(me_var, ""), {t.name: t for t in tools}

    def reply(mid, result=None, error=None) -> None:
        stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, **({"error": error} if error else {"result": result})}) + "\n")
        stdout.flush()

    for line in stdin:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:
            continue  # a notification: initialized, cancelled
        try:
            if method == "initialize":
                reply(mid, {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-06-18"),
                            "capabilities": {"tools": {}}, "serverInfo": {"name": name, "version": "1"},
                            **({"instructions": instructions} if instructions else {})})
            elif method == "ping":
                reply(mid, {})
            elif method == "tools/list":
                reply(mid, {"tools": [t.listed() for t in tools]})
            elif method == "tools/call":
                p = msg.get("params") or {}
                tool = by.get(p.get("name", ""))
                ok, text = call(tool, me, p.get("arguments") or {}) if tool else (False, f"no tool {p.get('name')}")
                reply(mid, {"content": [{"type": "text", "text": text}], "isError": not ok})
            else:
                reply(mid, error={"code": -32601, "message": f"no method {method}"})
        except Exception as e:  # noqa: BLE001 - one bad call must not end the server
            reply(mid, error={"code": -32603, "message": f"{type(e).__name__}: {e}"})


def main() -> None:
    ap = argparse.ArgumentParser(prog="python3 -m acppool.mcp", description="The pool's tools, ask and wait, over stdio.")
    ap.add_argument("--store", required=True, help="the pool's SQLite file")
    ap.add_argument("--table", default="pool")
    ap.add_argument("--me-var", default="ACPPOOL_AGENT", help="the variable naming the agent served")
    a = ap.parse_args()
    serve(pool_tools(SqliteStore(a.store, a.table)), "pool", a.me_var)


if __name__ == "__main__":
    main()
