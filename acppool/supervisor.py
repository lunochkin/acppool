"""The agents' supervisor: it owns each agent's ACP adapter process, so the app can restart
without ending a turn. Transport only: it starts sessions, sends prompts, steers, cancels and
holds permission requests until answered; what an agent does next is the app's to decide.

Commands come over a Unix socket, one JSON line each (`acppool.client`). What it knows
goes to files: the agents' file and one event log per agent. On start it resumes every session
the agents' file names. The app runs it with its `Config`: `main(config)`.
"""

import asyncio
import builtins
from contextlib import contextmanager
import datetime
import json
import os
import signal
import sys
import uuid
import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

PROTOCOL = 1
OUTPUT, DIFF, DIFFS = 6000, 20000, 4  # characters of a tool's output, of each side of a diff, and diffs per call, kept in the log
QUIET = {"available_commands_update", "session_info_update", "config_option_update", "current_mode_update",
         "agent_message_chunk", "agent_thought_chunk", "user_message_chunk", "usage_update"}


def text_prompt(text: str, images: bool = True) -> list[dict]:
    return [{"type": "text", "text": text}]


TASKS: set[asyncio.Task] = set()  # the loop keeps only weak references to tasks: these keep them alive


def spawn(coro) -> asyncio.Task:
    t = asyncio.create_task(coro)
    TASKS.add(t)
    t.add_done_callback(TASKS.discard)
    return t


@dataclass
class Kind:
    """An agent kind: its adapter's command line, and what the adapter offers beyond ACP."""
    command: Callable[[], list[str]]
    steer: str | None = None  # the extension method that sends a message into a running turn
    steer_params: Callable[[str | None, list[dict]], dict] | None = None  # that message's params; none: the Claude adapter's
    meta: Callable[["Agent", list[dict]], dict] | None = None  # a session's _meta, from the agent and its MCP servers
    chrome: bool = False  # whether it runs Claude in Chrome
    rate: Callable[[dict], tuple[str, dict] | None] | None = None  # a usage update's rate-limit report: its window and what it says
    options: dict[str, str] = dataclasses.field(default_factory=dict)  # session config options set on each session it opens
    # what an agent of the kind may choose for itself (model, effort), each to the adapter's config option, in the order
    # they are set: a model before its effort, as a model switch resets the effort
    settings: dict[str, str] = dataclasses.field(default_factory=dict)
    compact: str | None = None  # the prompt that compacts a session's context, "/compact" say; none: it is never compacted
    env: dict[str, str] = dataclasses.field(default_factory=dict)  # its adapter process's variables, over the supervisor's


@dataclass
class Config:
    """What an app gives the supervisor: where its state lives, the agent kinds, and the hooks it shapes sessions with."""
    socket: Path
    agents: Path  # each agent: its session, state, pending permission, last usage
    logs: Path  # one event log per agent, <name>.jsonl
    rates: Path | None = None  # the rate limits the agents last reported, by window; none kept without it
    kinds: dict[str, Kind] = dataclasses.field(default_factory=dict)
    servers: Callable[[str], list[dict]] = lambda name: []  # the MCP servers each session of the named agent gets
    env: Callable[[str, dict], dict] = lambda name, env: env  # the adapter process's environment, from the supervisor's
    prompt: Callable[[str, bool], list[dict]] = text_prompt  # a message as ACP content blocks; whether images are read
    restarts: int = 3  # tries in a row before an agent that keeps crashing is left failed
    backoff: float = 2  # seconds before a restart, times the failures so far

    @classmethod
    def under(cls, state: Path, **kw) -> "Config":
        """The state files in one folder: agentd.sock, agents.json, and sessions/."""
        return cls(socket=state / "agentd.sock", agents=state / "agents.json", logs=state / "sessions",
                   rates=state / "ratelimits.json", **kw)


def clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + f"\n… {len(text) - n} more characters"


def clipped(value):
    """A tool's input with each long string clipped: an edit's input holds whole files."""
    if isinstance(value, str):
        return clip(value, OUTPUT)
    if isinstance(value, dict):
        return {k: clipped(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clipped(v) for v in value[:50]]
    return value


def output_text(out) -> str:
    """A tool's output as text: an MCP result's text blocks joined, anything else as itself or as JSON."""
    if isinstance(out, list) and out and all(isinstance(c, dict) and c.get("type") == "text" for c in out):
        return "\n".join(c.get("text", "") for c in out)
    return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def private(path, flags: int) -> int:
    """An `open` opener: a file the supervisor makes is its user's alone, as its socket is."""
    return os.open(path, flags, 0o600)


def keep(path: Path, data) -> None:
    """A state file written whole, in one step, and private: prompts, tool output and the agents' environments are in them."""
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", opener=private) as f:
        os.fchmod(f.fileno(), 0o600)  # a .tmp left by an earlier version keeps its mode otherwise
        f.write(json.dumps(data, indent=1))
    tmp.replace(path)


class Gone(Exception):
    """The adapter process ended."""


class Connection:
    """JSON-RPC 2.0 over an adapter's stdio."""

    def __init__(self, on_notify, on_request, on_exit):
        self.on_notify, self.on_request, self.on_exit = on_notify, on_request, on_exit
        self.pending: dict[int, asyncio.Future] = {}
        self.next = 0
        self.proc = None

    async def open(self, cmd: list[str], cwd: str, env: dict, stderr: Path) -> None:
        stderr.parent.mkdir(parents=True, exist_ok=True)
        with open(stderr, "ab", opener=private) as err:
            self.proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=err, limit=64 * 1024 * 1024, start_new_session=True)
        self.reader = spawn(self.read())

    async def read(self) -> None:
        try:
            while True:
                try:
                    line = await self.proc.stdout.readline()
                except ValueError:  # a line past the limit: what it held is lost, a turn's end perhaps
                    break
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                try:
                    self.took(msg)
                except Exception as e:  # one message it cannot take is dropped, and the reading goes on
                    print(f"{now()} an adapter's message dropped: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(Gone())
            self.pending.clear()
            if self.proc.returncode is None:  # nobody reads it now: ended, so the agent restarts and is not left busy
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
            await self.proc.wait()
            self.on_exit(self.proc.returncode)

    def took(self, msg) -> None:
        if not isinstance(msg, dict):
            return
        if "method" not in msg:
            mid = msg.get("id")
            fut = self.pending.pop(mid, None) if isinstance(mid, int) else None
            if fut and not fut.done():
                fut.set_result(msg)
        elif "id" in msg:
            spawn(self.on_request(msg))
        else:
            self.on_notify(msg)

    async def send(self, msg: dict) -> None:
        if self.proc is None or self.proc.returncode is not None or self.proc.stdin.is_closing():
            raise Gone()
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", **msg}) + "\n").encode())
        await self.proc.stdin.drain()

    async def call(self, method: str, params: dict, timeout: float | None = 180) -> dict:
        self.next += 1
        fut = asyncio.get_running_loop().create_future()
        self.pending[self.next] = fut
        await self.send({"id": self.next, "method": method, "params": params})
        msg = await asyncio.wait_for(fut, timeout)
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error'].get('message')}")
        return msg.get("result") or {}

    async def close(self) -> None:
        if self.proc is None:
            return
        if self.proc.returncode is None:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), 5)
            except asyncio.TimeoutError:
                self.proc.kill()
        await asyncio.wait({self.reader}, timeout=2)  # its exit seen before the caller goes on; a child may hold the pipe open


class Agent:
    def __init__(self, sup: "Supervisor", name: str, kind: str, cwd: str, env: dict | None = None,
                 session: str | None = None, chrome: bool = False, dirs: list[str] | None = None, settings: dict | None = None):
        self.sup, self.name, self.kind, self.cwd, self.env = sup, name, kind, cwd, env or {}
        self.dirs = dirs or []  # folders beyond its own it may work in
        self.chrome = chrome  # Claude in Chrome: the person's own browser, so only when asked for
        self.settings: dict[str, str] = dict(settings or {})  # its own choices, set again on every session it opens
        self.choices: dict[str, dict] = {}  # what the adapter offers for each setting, and its value now
        self.defaults: dict[str, str] = {}  # each setting's value as the adapter opened the session, before any choice
        self.session, self.state, self.since = session, "starting", now()
        self.error: str | None = None
        self.permissions: dict[str, dict] = {}
        self.dispatches: builtins.set[str] | None = None
        self.target_session: str | None = None
        self.switching = False  # hold the reservation even if the adapter crashes and changes state
        self.restart_task: asyncio.Task | None = None
        self.images = False  # whether its adapter reads images in a prompt, as it said on initialize
        self.loads = False  # whether its adapter loads a session, for one that cannot resume it
        self.loading = False  # a load replays the session's history: none of it is logged again
        self.usage: dict = {}
        self.spent: float | None = None  # the session's cost so far, as the adapter last reported it; unknown after a resume
        self.adapter: Connection | None = None
        self.text: dict[str, list[str]] = {"message": [], "thought": []}
        self.calls: dict[str | None, dict] = {}
        self.stopping, self.failures = False, 0
        self.last: dict[str, Any] = {"began": None, "stop": None}  # its latest turn: when it began and how it ended (None while it runs)

    def public(self) -> dict:
        permission = next(iter(self.permissions.values()), None)
        kind = self.config.kinds.get(self.kind)  # none: an agent kept from a configuration that had its kind
        return {"agent": self.kind, "cwd": self.cwd, "dirs": self.dirs, "session": self.session, "state": self.state,
                "chrome": self.chrome, "settings": self.settings, "choices": self.choices, "compact": kind and kind.compact, "since": self.since, "error": self.error,
                "usage": self.usage, "turn": self.last,
                "permission": permission and {k: v for k, v in permission.items() if k != "rpc"}}

    @property
    def conn(self) -> Connection:
        """Its adapter's connection; Gone while it has none."""
        if self.adapter is None:
            raise Gone()
        return self.adapter

    def set(self, state: str, error: str | None = None) -> None:
        self.state, self.since, self.error = state, now(), error
        self.sup.save()

    @property
    def config(self) -> Config:
        return self.sup.config

    def record(self, kind: str, **data) -> None:
        self.config.logs.mkdir(parents=True, exist_ok=True)
        with open(self.config.logs / f"{self.name}.jsonl", "a", opener=private) as f:
            f.write(json.dumps({"at": now(), "kind": kind, **data}) + "\n")

    def flush(self) -> None:
        for kind, buf in self.text.items():
            if buf:
                self.record(kind, text="".join(buf))
                buf.clear()

    async def open(self, resume: bool) -> None:
        self.set("starting")
        self.adapter = Connection(self.notified, self.requested, self.exited)
        kind = self.config.kinds[self.kind]
        env = self.config.env(self.name, {**os.environ, **kind.env, **self.env})
        await self.conn.open(kind.command(), self.cwd, env, self.config.logs / f"{self.name}.stderr")
        init = await self.conn.call("initialize", {"protocolVersion": PROTOCOL, "clientCapabilities": {
            "fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}})
        self.images = bool(((init or {}).get("agentCapabilities") or {}).get("promptCapabilities", {}).get("image"))
        self.loads = bool(((init or {}).get("agentCapabilities") or {}).get("loadSession"))
        if resume and self.session:
            try:
                await self.restore(self.session)
            except (RuntimeError, asyncio.TimeoutError) as e:
                # a session cleared and never prompted has no transcript to resume: it held nothing. Any other is lost
                # with what it held, so the turn it ran counts as interrupted: the app sends its job again
                old = self.session
                self.session = await self.new_session()
                self.began("lost", previous=old, lost=str(e) or type(e).__name__)
                self.usage, self.spent = {}, 0.0
                if "Resource not found" not in str(e):
                    self.last = {**self.last, "stop": "interrupted"}
            else:
                await self.configure(self.session)
                self.record("resumed", session=self.session)
                self.spent = None
        else:
            self.session = await self.new_session(strict=True)
            self.began("start")
            self.usage, self.spent = {}, 0.0
        self.failures = 0
        self.set("idle")

    async def restore(self, session: str) -> None:
        """An earlier session taken up in this adapter: resumed, or, by an agent that cannot resume one but loads it,
        loaded, the history it replays left out of the log."""
        try:
            self.offered(await self.conn.call("session/resume", {"sessionId": session, **self.setup()}), opening=True)
            return
        except RuntimeError as e:
            if "Method not found" not in str(e) or not self.loads:
                raise
        self.loading = True
        try:
            self.offered(await self.conn.call("session/load", {"sessionId": session, **self.setup()}), opening=True)
        finally:
            self.loading = False

    async def new_session(self, strict: bool = False) -> str:
        r = await self.conn.call("session/new", self.setup())
        self.offered(r, opening=True)
        await self.configure(r["sessionId"], strict)
        return r["sessionId"]

    async def configure(self, session: str, strict: bool = False) -> None:
        """The kind's session options, then the agent's own settings, set again on every session: an adapter starts
        each at its own defaults. A setting the adapter now refuses is dropped, the session kept; strict, it fails."""
        kind = self.config.kinds[self.kind]
        for option, value in kind.options.items():
            await self.set_option(session, option, value)
        for name, option in kind.settings.items():
            if name not in self.settings:
                continue
            try:
                await self.set_option(session, option, self.settings[name])
            except RuntimeError as e:
                if strict:
                    raise
                self.record("setting", name=name, value=self.settings.pop(name), refused=str(e))

    async def set_option(self, session: str, option: str, value: str) -> None:
        self.offered(await self.conn.call("session/set_config_option", {"sessionId": session, "configId": option, "value": value}, timeout=30))

    def offered(self, got: dict | None, opening: bool = False) -> None:
        """The settings' choices and values from the adapter's config options, in a reply or an update; opening a
        session, the values it starts at are the defaults a setting cleared goes back to."""
        by_id = {o.get("id"): o for o in (got or {}).get("configOptions") or []}
        for name, option in self.config.kinds[self.kind].settings.items():
            if not (o := by_id.get(option)):
                continue
            flat = [x for e in o.get("options") or [] for x in (e.get("options") if "group" in e else [e])]
            self.choices[name] = {"value": o.get("currentValue"), "options": [
                {"value": x["value"], "name": x.get("name") or x["value"], **({"description": x["description"]} if x.get("description") else {})}
                for x in flat if "value" in x]}
            if opening:
                self.defaults[name] = o.get("currentValue")

    async def choose(self, changes: dict[str, str | None]) -> dict:
        """Its settings changed in the session now, and kept for every later one; an empty value goes back to the
        adapter's default. Between turns only; a value the adapter refuses leaves the setting as it was."""
        kind = self.config.kinds[self.kind]
        if unknown := [n for n in changes if n not in kind.settings]:
            raise RuntimeError(f"{self.name} runs {self.kind}, which has no setting {', '.join(unknown)}")
        if self.state != "idle" or not (session := self.session):
            raise RuntimeError(f"{self.name} is {self.state}: wait for its turn to end")
        self.switching = True
        try:
            for name, option in kind.settings.items():
                again = name != "model" and "model" in changes and name in self.settings  # a model switch resets it
                if name not in changes and not again:
                    continue
                value = changes.get(name, self.settings.get(name)) or None
                if value is None and self.defaults.get(name) is None:
                    self.settings.pop(name, None)  # the adapter's default comes with its next session
                    continue
                await self.set_option(session, option, value or self.defaults[name])
                if value is None:
                    self.settings.pop(name, None)
                else:
                    self.settings[name] = value
            self.record("settings", settings=self.settings)
            self.sup.save()
            return {"settings": self.settings, "choices": self.choices}
        finally:
            self.switching = False

    def began(self, why: str, **data) -> None:
        """A session's first line in the log: it cuts the log into sessions, each with why it began (start, clear,
        run, lost, resume) and the folder and agent it can be resumed in."""
        self.record("session", session=self.session, why=why, cwd=self.cwd, agent=self.kind, **{k: v for k, v in data.items() if v})

    def setup(self) -> dict:
        """A session's folder, the app's MCP servers for this agent, and its kind's _meta."""
        servers = self.config.servers(self.name)
        out: dict[str, Any] = {"cwd": self.cwd, "mcpServers": servers}
        if self.dirs:
            out["additionalDirectories"] = self.dirs
        if meta := self.config.kinds[self.kind].meta:
            out["_meta"] = meta(self, servers)
        return out

    def notified(self, msg: dict) -> None:
        if msg.get("method") != "session/update":
            return
        u = msg["params"]["update"]
        kind = u.get("sessionUpdate")
        if self.loading and kind != "usage_update":  # the history a load replays, already in the log
            return
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            if u.get("content", {}).get("type") == "text":
                self.text["message" if kind == "agent_message_chunk" else "thought"].append(u["content"]["text"])
            return
        if kind == "config_option_update":
            self.offered(u)
            self.sup.save()
            return
        if kind == "usage_update":
            self.usage = {k: u[k] for k in ("used", "size", "cost") if k in u}
            if (rate := self.config.kinds[self.kind].rate) and (got := rate(u)):
                self.sup.rate(*got)
            return
        if kind in QUIET:
            return
        self.flush()
        if kind in ("tool_call", "tool_call_update"):
            self.tool(u)
        elif kind == "plan":
            self.record("plan", entries=u.get("entries"))
        else:
            self.record("update", update=kind)

    def tool(self, u: dict) -> None:
        """A tool call is logged once its input says what it does (the first event names only its kind), and again
        when it ends, with its output and the diffs of what it edited."""
        cid = u.get("toolCallId")
        call = self.calls.setdefault(cid, {"name": u.get("name") or ((u.get("_meta") or {}).get("claudeCode") or {}).get("toolName"),
                                           "tool": u.get("kind"), "title": None, "input": None, "output": None, "diffs": [],
                                           "logged": False})
        for key, field in (("title", "title"), ("kind", "tool"), ("rawInput", "input")):
            if u.get(key):
                call[field] = u[key]
        if u.get("rawOutput") is not None:
            call["output"] = output_text(u["rawOutput"])
        for c in u.get("content") or []:
            # one per file, the first: an edit is sent as the snippet it changed, then again as the whole file
            if c.get("type") == "diff" and len(call["diffs"]) < DIFFS and c.get("path") not in {x["path"] for x in call["diffs"]}:
                call["diffs"].append({"path": c.get("path"), "old": clip(c.get("oldText") or "", DIFF), "new": clip(c.get("newText") or "", DIFF)})
        ends = u.get("status") in ("completed", "failed")
        if not call["logged"] and (u.get("rawInput") or ends):
            call["logged"] = True
            self.record("tool", id=cid, name=call["name"], tool=call["tool"], title=call["title"], input=clipped(call["input"]))
        if ends:
            self.record("tool_done", id=cid, status=u["status"], title=call["title"], output=clip(call["output"] or "", OUTPUT),
                        diffs=call["diffs"])
            self.calls.pop(cid, None)

    async def requested(self, msg: dict) -> None:
        if msg["method"] != "session/request_permission":
            await self.conn.send({"id": msg["id"], "error": {"code": -32601, "message": "not supported"}})
            return
        self.flush()
        p = msg["params"]
        request = uuid.uuid4().hex
        # Boards round-trip the displayed option ID. Scope it to this request even across adapter restarts.
        opts = [{"id": f"{request}:{o['optionId']}", "name": o.get("name") or o["optionId"], "kind": o.get("kind")}
                for o in p.get("options", [])]
        call = p.get("toolCall") or {}
        permission = {"id": request, "rpc": msg["id"], "call": call.get("toolCallId"), "tool": call.get("title"), "options": opts}
        self.permissions[request] = permission
        self.record("permission", request=request, call=permission["call"], tool=permission["tool"], options=opts)
        self.set("asking")

    def exited(self, code: int | None) -> None:
        self.flush()
        if self.stopping:
            return
        if self.state in ("busy", "asking"):
            self.last = {**self.last, "stop": "interrupted"}
        self.permissions.clear()
        self.failures += 1
        self.record("crashed", code=code)
        if self.failures > self.config.restarts:
            self.set("failed", f"the adapter exited ({code}) {self.config.restarts} times in a row")
            return
        self.set("crashed", f"the adapter exited ({code})")
        self.restart_task = spawn(self.restart())

    async def restart(self) -> None:
        await asyncio.sleep(self.config.backoff * self.failures)
        if self.stopping or self.sup.agents.get(self.name) is not self:
            return
        try:
            await self.open(resume=True)
        except Exception as e:
            self.set("failed", str(e))
            if self.adapter:
                await self.adapter.close()  # a half-opened adapter would outlive the supervisor: its own process group

    def accepted_dispatches(self) -> builtins.set[str]:  # in this class, set alone is the method
        """Restore prompt receipts from the event log once, including after a supervisor restart."""
        if self.dispatches is None:
            accepted: builtins.set[str] = set()
            path = self.config.logs / f"{self.name}.jsonl"
            if path.exists():
                with path.open("rb") as log:
                    for line in log:
                        if b'"dispatch":' not in line:
                            continue
                        try:
                            event = json.loads(line)
                        except ValueError:
                            continue
                        if event.get("kind") in ("prompt", "interrupted") and event.get("dispatch"):
                            accepted.add(event["dispatch"])
            self.dispatches = accepted
        return self.dispatches

    async def prompt(self, text: str, job: dict | None = None, dispatch: str | None = None) -> dict:
        """A turn; a job's prompt names the job, so a session's log says which work it did."""
        if dispatch and (dispatch == self.last.get("dispatch") or dispatch in self.accepted_dispatches()):
            return {}
        if self.state != "idle":
            raise RuntimeError(f"{self.name} is {self.state}: steer it, or wait for its turn to end")
        # A crash may have saved the receipt before the prompt reached the log.
        # Archive that interrupted receipt before replacing the durable turn.
        previous_id = self.last.get("dispatch")
        if previous_id and previous_id not in self.accepted_dispatches():
            self.record("interrupted", dispatch=previous_id)
            self.accepted_dispatches().add(previous_id)
        previous = self.state, self.since, self.error, self.last
        receipt = {"dispatch": dispatch} if dispatch else {}
        self.last = {"began": now(), "stop": None, **receipt}
        try:
            self.set("busy")  # atomic agents.json write: receipt and execution state become durable together
        except Exception:
            self.state, self.since, self.error, self.last = previous
            raise
        try:
            self.record("prompt", text=text, **({"job": job} if job else {}), **receipt)
        except Exception:
            self.last["stop"] = "interrupted"
            self.set("idle")
            raise
        if dispatch:
            self.accepted_dispatches().add(dispatch)
        spawn(self.turn(text))
        return {}

    async def turn(self, text: str) -> None:
        try:
            r = await self.conn.call("session/prompt", {"sessionId": self.session, "prompt": self.config.prompt(text, self.images)},
                                     timeout=None)
        except Gone:
            return  # exited() records it and restarts
        except Exception as e:
            self.flush()
            self.permissions.clear()
            self.record("turn", stop="error", error=str(e))
            self.last.update(stop="error", error=str(e))
            self.set("idle", str(e))
            return
        self.flush()
        models = ((r.get("_meta") or {}).get("quota") or {}).get("model_usage")
        self.record("turn", stop=r.get("stopReason"), usage=r.get("usage"), models=models, cost=self.turn_cost())
        self.last["stop"] = r.get("stopReason") or "end_turn"
        self.permissions.clear()
        self.set("idle")

    def turn_cost(self) -> float | None:
        """What the turn added to the session's cost. A resumed session's first report holds its history, so it only sets the base."""
        total = (self.usage.get("cost") or {}).get("amount")
        if not isinstance(total, (int, float)):
            return None
        spent, self.spent = self.spent, total
        return round(total - spent, 6) if spent is not None and total >= spent else None

    async def steer(self, text: str) -> dict:
        if self.state not in ("busy", "asking"):
            raise RuntimeError(f"{self.name} is {self.state}: send it a prompt instead")
        kind = self.config.kinds[self.kind]
        if not (method := kind.steer):
            raise RuntimeError(f"{self.name} runs {self.kind}, which takes no message during a turn")
        blocks = self.config.prompt(text, self.images)
        # a turn that just ended takes no steer: the Claude adapter is told not to start one, and the app queues the message
        params = kind.steer_params(self.session, blocks) if kind.steer_params else {
            "sessionId": self.session, "prompt": blocks, "_meta": {"steering": {"idleBehavior": "promptRequired"}}}
        r = await self.conn.call(method, params, timeout=60)
        outcome = r["status"] if "status" in r else r.get("outcome")  # Grok says queued; the Claude adapter says injected
        if outcome not in (None, "injected", "queued"):
            raise RuntimeError(f"{self.name} took no message: {r.get('reason') or outcome}")
        self.record("steer", text=text, outcome=outcome)
        return {"outcome": outcome}

    async def cancel(self) -> dict:
        if self.state not in ("busy", "asking"):
            raise RuntimeError(f"{self.name} is {self.state}: nothing to cancel")
        pending = list(self.permissions.values())
        self.permissions.clear()
        for perm in pending:
            await self.conn.send({"id": perm["rpc"], "result": {"outcome": {"outcome": "cancelled"}}})
        await self.conn.send({"method": "session/cancel", "params": {"sessionId": self.session}})
        self.record("cancel")
        return {}

    async def answer(self, option: str) -> dict:
        request, _, adapter_option = option.partition(":")
        perm = self.permissions.get(request)
        if not perm or option not in {o["id"] for o in perm["options"]}:
            raise RuntimeError("no option for that permission request")
        del self.permissions[request]
        await self.conn.send({"id": perm["rpc"], "result": {"outcome": {"outcome": "selected", "optionId": adapter_option}}})
        self.record("answer", request=request, option=adapter_option)
        if self.state == "asking":
            self.set("asking" if self.permissions else "busy")
        return {}

    @contextmanager
    def reserve_idle(self):
        if self.state != "idle":
            raise RuntimeError(f"{self.name} is {self.state}: cancel its turn first")
        self.switching = True
        try:
            self.set("switching")
            yield
        finally:
            self.switching = False
            if self.state == "switching":
                self.set("idle")

    async def reset(self, why: str = "clear", run: str = "", before_reset=None) -> dict:
        """Reserve the idle worker through undo, session creation and release of the old session."""
        with self.reserve_idle():
            old = self.session
            if before_reset:
                await before_reset()
                if self.state != "switching":
                    raise RuntimeError("worker changed during reset")
            session = await self.new_session()
            self.session = session
            await self.close(old)
            self.began(why, previous=old, run=run)
            self.usage, self.spent = {}, 0.0
            return {"session": session}

    async def resume(self, session: str, run: str = "") -> dict:
        if self.state != "idle":
            raise RuntimeError(f"{self.name} is {self.state}: cancel its turn first")
        if session == self.session:
            return {"session": session}
        self.target_session = session
        self.switching = True
        self.set("switching")
        try:
            await self.restore(session)
            try:
                await self.configure(session)
            except Exception:
                await self.close(session)
                raise
            old, self.session = self.session, session
            await self.close(old)
            self.began("resume", previous=old, run=run)
            self.usage, self.spent = {}, None
            return {"session": session}
        finally:
            self.target_session = None
            self.switching = False
            if self.state == "switching":
                self.set("idle")

    async def close(self, session: str | None) -> None:
        try:
            await self.conn.call("session/close", {"sessionId": session}, timeout=30)
        except Exception:
            pass  # closing only frees the adapter's resources

    async def use_chrome(self, on: bool) -> dict:
        """Claude in Chrome on or off: its adapter starts again and resumes the session, the flag set at the start."""
        if not self.config.kinds[self.kind].chrome:
            raise RuntimeError(f"{self.name} runs {self.kind}: Claude in Chrome is Claude's only")
        if self.state != "idle":
            raise RuntimeError(f"{self.name} is {self.state}: wait for its turn to end")
        if on == self.chrome:
            return {}
        self.chrome = on
        self.switching = True  # between its adapters it takes no command: a prompt would be accepted and never run
        try:
            self.stopping = True
            self.set("starting")
            await self.conn.close()
            await asyncio.gather(self.conn.reader, return_exceptions=True)  # its exit seen while stopping, not as a crash
            self.stopping = False
            self.record("chrome", on=on)
            await self.sup.opened(self, resume=True)
            if self.state == "failed":  # back as it was, so a flag it cannot start with leaves it working
                error, self.chrome, self.stopping = self.error, not on, False
                self.record("chrome", on=not on, undone=error)
                await self.sup.opened(self, resume=True)
                raise RuntimeError(f"it could not start with Claude in Chrome {'on' if on else 'off'}: {error}")
            return {}
        finally:
            self.switching = False

    async def stop(self) -> None:
        self.stopping = True
        if self.restart_task and not self.restart_task.done():
            self.restart_task.cancel()
            await asyncio.gather(self.restart_task, return_exceptions=True)
        if self.adapter:
            await self.adapter.close()


class Supervisor:
    def __init__(self, config: Config):
        self.config = config
        self.agents: dict[str, Agent] = {}
        self.rates: dict[str, dict] = {}
        self.clients: set[asyncio.StreamWriter] = set()

    def save(self) -> None:
        # env is kept for the next start only: it may hold secrets, so status and `client.agents` leave it out
        keep(self.config.agents, {n: {**a.public(), "env": a.env} for n, a in self.agents.items()})

    def rate(self, window: str, info: dict) -> None:
        """A rate-limit report from a turn, kept by its window for the app's usage forecast."""
        if not self.config.rates:
            return
        self.rates[window] = {**info, "at": now()}
        keep(self.config.rates, self.rates)

    async def resume_all(self) -> None:
        try:
            known = json.loads(self.config.agents.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            known = {}
        if self.config.rates:
            try:
                self.rates = json.loads(self.config.rates.read_text())
            except (FileNotFoundError, json.JSONDecodeError):
                pass
        for name, a in known.items():
            agent = self.agents[name] = Agent(self, name, a["agent"], a["cwd"], a.get("env"), a.get("session"), bool(a.get("chrome")),
                                              a.get("dirs"), a.get("settings"))
            agent.last = a.get("turn") or agent.last
            if a.get("state") in ("busy", "asking", "crashed"):
                agent.record("interrupted", state=a["state"])
                agent.last = {**agent.last, "stop": "interrupted"}
            spawn(self.opened(agent, resume=True))
        self.save()

    async def opened(self, agent: Agent, resume: bool) -> None:
        try:
            await agent.open(resume)
        except Exception as e:
            agent.record("failed", error=str(e))
            agent.set("failed", str(e))
            await agent.stop()

    async def handle(self, req: dict, on_reserved=None) -> dict:
        op, name = req.get("op"), req.get("name") or ""
        if op == "status":
            return {"agents": {n: a.public() for n, a in self.agents.items()}}
        if op == "start":
            if not name or name in self.agents:
                raise RuntimeError(f"{name} already runs" if name else "a name is needed")
            kind = req.get("agent", "claude")
            if kind not in self.config.kinds:
                raise RuntimeError(f"unknown agent {kind}")
            if unknown := [n for n in req.get("settings") or {} if n not in self.config.kinds[kind].settings]:
                raise RuntimeError(f"{kind} has no setting {', '.join(unknown)}")
            if not Path(req.get("cwd") or "").is_dir():
                raise RuntimeError(f"no folder {req.get('cwd')}")
            new = self.agents[name] = Agent(self, name, kind, req["cwd"], req.get("env"), dirs=req.get("dirs"),
                                            settings={k: v for k, v in (req.get("settings") or {}).items() if v})
            await self.opened(new, resume=False)
            if new.state == "failed":
                del self.agents[name]
                self.save()
                raise RuntimeError(new.error)
            return {"session": new.session}
        if name not in self.agents:
            raise RuntimeError(f"no agent {name}")
        agent = self.agents[name]
        if agent.switching:
            raise RuntimeError(f"{name} is switching sessions or restarting its adapter")
        if op == "stop":
            await agent.stop()
            agent.record("stopped")
            del self.agents[name]
            self.save()
            return {}
        if agent.state in ("starting", "crashed", "failed"):
            raise RuntimeError(f"{name} is {agent.state}" + (f": {agent.error}" if agent.error else ""))
        if op == "prompt":
            if req.get("session") and req["session"] != agent.session:
                raise RuntimeError("the prompt belongs to an earlier session")
            return await agent.prompt(req["text"], req.get("job"), req.get("dispatch"))
        if op == "steer":
            return await agent.steer(req["text"])
        if op == "cancel":
            return await agent.cancel()
        if op == "answer":
            return await agent.answer(req["option"])
        if op == "reserve" and on_reserved:
            with agent.reserve_idle():
                await on_reserved()
            return {}
        if op == "reset" or (op == "reserved_reset" and on_reserved):
            return await agent.reset(req.get("why") or "clear", req.get("run") or "", on_reserved)
        if op == "resume":
            if any(req["session"] in (a.session, a.target_session) for n, a in self.agents.items() if n != name):
                raise RuntimeError(f"{req['session']} is another agent's session now")
            return await agent.resume(req["session"], req.get("run") or "")
        if op == "chrome":
            return await agent.use_chrome(bool(req.get("on")))
        if op == "settings":
            return await agent.choose(req.get("settings") or {})
        raise RuntimeError(f"unknown op {op}")

    async def client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def wait_for_commit():
            writer.write(b'{"reserved":true}\n')
            await writer.drain()
            line = await reader.readline()
            if not line or json.loads(line) != {"commit": True}:
                raise RuntimeError("reset reservation released")

        self.clients.add(writer)
        try:
            while line := await reader.readline():
                try:
                    req = json.loads(line)
                    reply = {"ok": True, **await self.handle(req, wait_for_commit if req.get("op") in ("reserve", "reserved_reset") else None)}
                except Exception as e:
                    reply = {"ok": False, "error": str(e) or type(e).__name__}
                writer.write((json.dumps(reply) + "\n").encode())
                await writer.drain()
        except ConnectionError:
            pass  # a disconnected reset client releases its reservation in reset()
        finally:
            self.clients.discard(writer)
            writer.close()

    async def serve(self, path: Path | None = None, stop: asyncio.Event | None = None) -> None:
        path = path or self.config.socket
        if len(str(path)) > 100:
            raise SystemExit(f"the socket path is too long for a Unix socket: {path}")
        try:
            _, w = await asyncio.open_unix_connection(str(path))
            w.close()
            raise SystemExit("another supervisor already runs")
        except (FileNotFoundError, ConnectionRefusedError):
            path.unlink(missing_ok=True)
        server = await asyncio.start_unix_server(self.client, str(path))
        os.chmod(path, 0o600)  # only this user drives the agents
        self.config.logs.mkdir(parents=True, exist_ok=True)
        os.chmod(self.config.logs, 0o700)  # and only this user reads what they did, logs of an earlier version included
        await self.resume_all()
        if stop is None:
            stop = asyncio.Event()
            for sig in (signal.SIGTERM, signal.SIGINT):
                asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await stop.wait()
        server.close()  # no new client; one still connected must not keep the agents running
        for agent in self.agents.values():
            await agent.stop()  # agents.json keeps them: the next start resumes each
        for writer in list(self.clients):
            writer.close()
        try:
            await asyncio.wait_for(server.wait_closed(), 5)
        except asyncio.TimeoutError:
            pass
        path.unlink(missing_ok=True)


def main(config: Config) -> None:
    config.agents.parent.mkdir(parents=True, exist_ok=True)
    print(f"{now()} agents' supervisor starts, pid {os.getpid()}", file=sys.stderr, flush=True)
    asyncio.run(Supervisor(config).serve())
