"""A board in the browser: tasks you write, each given to a worker with one button, and each worker's thread, on
acppool's components (examples/web/src). Its server is the standard library's: the page, the board's state, the
workers' timelines and their actions (acppool.control), on http://localhost:8791.

    (cd examples/web && npm install && npm run build)   # once, and after a change to the page
    python3 examples/web/server.py

The supervisor is examples/agentd.py, started here when none answers; it outlives the board, and so do the turns.
"""

import contextlib
import datetime
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent.parent)]  # examples/agentd.py, and acppool itself, uninstalled

from agentd import DB, STATE, UPLOADS

from acppool import client, control, pool, push, sessions

PORT = int(os.environ.get("ACPPOOL_EXAMPLE_PORT") or 8791)
DIST = HERE / "dist"
TASKS = STATE / "tasks.json"
ACTIVITY = STATE / "activity.jsonl"
HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
LOCK = threading.Lock()


class Supervisor:
    """push.Supervisor: commands over the socket, the agents from the file it keeps."""

    def call(self, op: str, **args) -> dict:
        return client.call(STATE / "agentd.sock", op, **args)

    def agents(self) -> dict[str, dict]:
        return client.agents(STATE / "agents.json")


def now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


@contextlib.contextmanager
def task_connection():
    STATE.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(DB, timeout=30)) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone():
            db.execute("BEGIN IMMEDIATE")
            # A concurrent board may have finished the migration while we waited.
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone():
                db.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, notes TEXT, at TEXT)")
                rows = json.loads(TASKS.read_text()) if TASKS.exists() else []
                seen = set()
                for row in rows:
                    task_id = row["id"] if row["id"] not in seen else uuid.uuid4().hex
                    seen.add(task_id)
                    db.execute("INSERT INTO tasks VALUES (?, ?, ?, ?)",
                               (task_id, row["title"], row.get("notes", ""), row["at"]))
            db.commit()
        db.row_factory = sqlite3.Row
        yield db


def tasks() -> list[dict]:
    with task_connection() as db:
        return [dict(row) for row in db.execute("SELECT * FROM tasks ORDER BY rowid")]


def activity(by: str = "", since: str = "") -> list[dict]:
    """The board's events, oldest first: what it and you did with the workers."""
    try:
        evs = [json.loads(line) for line in ACTIVITY.read_text().splitlines() if line.strip()]
    except OSError:
        return []
    return [e for e in evs if (not by or e.get("by") == by) and e["at"] >= since]


class Board(push.App):
    """The board's jobs: a task is given by its id, and its brief is what you wrote; a job is one turn."""
    home = "the board"

    def brief(self, item: dict, worker: str) -> str:
        t = next((t for t in tasks() if t["id"] == item["name"]), None)
        note = f"\n\nA note with it: {item['note']}" if item.get("note") else ""
        return (f"{t['title']}\n\n{t.get('notes', '')}".strip() if t else item["name"]) + note

    def record(self, action: str, worker: str, text: str, item: dict | None = None) -> None:
        ev = {"at": now(), "action": action, "by": worker, "text": text, **({"kind": item["kind"], "name": item["name"]} if item else {})}
        with LOCK:
            STATE.mkdir(exist_ok=True)
            with ACTIVITY.open("a") as f:
                f.write(json.dumps(ev) + "\n")


STORE, SUP = pool.SqliteStore(DB), Supervisor()
APP = Board(STORE, SUP)


def progress(ts: list[dict], workers: list[dict]) -> list[dict]:
    """Each task with where it stands: with a worker now (its job, or in its queue), done by the worker it was last given
    to, taken back, or open."""
    last: dict[str, dict] = {}
    for e in activity():
        if e.get("kind") == "task" and e.get("action") in ("assign", "queue", "drop", "takeback"):
            last[e["name"]] = e
    out = []
    for t in ts:
        holder = next((w for w in workers if (w["job"] or {}).get("name") == t["id"]), None)
        queued = next((w for w in workers if any(q["name"] == t["id"] for q in w.get("queue", []))), None)
        e = last.get(t["id"])
        state = ("working" if holder else "queued" if queued else "open" if not e
                 else "back" if e["action"] in ("drop", "takeback") else "done")
        out.append({**t, "state": state, "by": (holder or queued or {}).get("name") or (e or {}).get("by"), "since": (e or {}).get("at")})
    return out


def state() -> dict:
    workers = [{**w, "context": push.context(w["live"] or {})} for w in pool.workers(STORE, SUP.agents())]
    return {"tasks": progress(tasks(), workers), "workers": workers}


def timeline(name: str) -> list[dict]:
    """The worker's current session, as acppool draws it, with the board's events by it."""
    ss = sessions.sessions(STATE / "sessions", name)
    if not ss:
        return []
    s = ss[-1]
    lead = (datetime.datetime.fromisoformat(s["at"]) - datetime.timedelta(seconds=60)).isoformat(timespec="seconds") if s["at"] else ""
    job = lambda ev: {"kind": ev["kind"], "name": ev["name"]} if ev["action"] == "assign" and ev.get("name") else None
    return sessions.blocks(STATE / "sessions", name, s, activity(name, lead), job_of=job,
                           during=frozenset({"ask"}), hidden=frozenset({"take", "start", "permit"}), keep=80)  # an answered permission shows on its call


def join(kind: str, folder: str) -> dict:
    cwd = str(Path(folder or ".").expanduser().resolve())
    name = pool.join(STORE, set(SUP.agents()), cwd, kind)
    try:
        SUP.call("start", name=name, agent=kind, cwd=cwd)
    except RuntimeError:
        pool.leave(STORE, name)
        raise
    APP.record("join", name, cwd)
    return {"name": name}


def answer(worker: str, arg: str) -> None:
    reply = json.loads(arg)
    if not isinstance(reply, dict) or not all(isinstance(reply.get(k), str) for k in ("text", "question_id")):
        raise ValueError("send the displayed question ID and its answer")
    control.answer(APP, worker, reply["text"], reply["question_id"])


# each action on a worker, as acppool.control does it; arg is the page's one string
ACTS = {
    "give": lambda w, arg: {"place": control.give(APP, w, {"kind": "task", **json.loads(arg)})},
    "message": lambda w, arg: control.say(APP, w, arg),
    "answer": answer,
    "permit": lambda w, arg: control.permit(APP, w, arg),
    "continue": lambda w, arg: control.carry_on(APP, w, arg),
    "takeback": lambda w, arg: control.takeback(APP, w),
    "drop": lambda w, arg: control.drop(APP, w),
    "interrupt": lambda w, arg: control.interrupt(APP, w),
    "release": lambda w, arg: control.hold(APP, w, False),
    "compact": lambda w, arg: control.compact(APP, w),
    "clear": lambda w, arg: control.clear(APP, w),
    "remove": lambda w, arg: control.remove(APP, w),
}


def task_act(body: dict) -> dict:
    with task_connection() as db:
        if body["action"] == "add":
            t = {"id": uuid.uuid4().hex, "title": body["title"].strip(), "notes": body.get("notes", "").strip(), "at": now()}
            if not t["title"]:
                raise ValueError("a task needs a title")
            db.execute("INSERT INTO tasks VALUES (:id, :title, :notes, :at)", t)
            return t
        if body["action"] != "delete":
            raise ValueError("unknown task action")
        db.execute("DELETE FROM tasks WHERE id = ?", (body["id"],))
        return {}



class Handler(BaseHTTPRequestHandler):
    def reply(self, data, code: int = 200, kind: str = "application/json", *, download: bool = False) -> None:
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if download:
            self.send_header("Content-Disposition", "attachment")
            self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def local(self) -> bool:
        """Only this machine's pages: the Host is ours, and a write comes from a page of ours."""
        if self.headers.get("Host") not in HOSTS:
            return False
        origin = self.headers.get("Origin")
        return self.command == "GET" or (origin is not None and origin.split("//", 1)[-1] in HOSTS)

    def do_GET(self) -> None:
        if not self.local():
            return self.reply({"error": "not from this board"}, 403)
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/api/state":
            return self.reply(state())
        if url.path == "/api/timeline":
            return self.reply(timeline(q.get("name", "")))
        if url.path.startswith("/uploads/") and (f := UPLOADS.path_of(url.path.rsplit("/", 1)[1])):
            return self.reply(f.read_bytes(), kind="application/octet-stream", download=True)
        f = (DIST / url.path.lstrip("/")).resolve()
        if url.path == "/" or not f.is_file() or DIST not in f.parents:
            f = DIST / "index.html"
        if not f.is_file():
            return self.reply(b"Build the page first: cd examples/web && npm install && npm run build", 404, "text/plain")
        kind = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}.get(f.suffix, "text/html")
        self.reply(f.read_bytes(), kind=kind)

    def do_POST(self) -> None:
        if not self.local():
            return self.reply({"error": "not from this board"}, 403)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/act":
                out = ACTS[body["action"]](body["worker"], body.get("arg", "")) or {}
            elif self.path == "/api/join":
                out = join(body["kind"], body.get("folder", ""))
            elif self.path == "/api/task":
                out = task_act(body)
            elif self.path == "/api/upload":
                out = UPLOADS.save(body.get("name") or "file", body.get("type") or "", body["data"].split(",", 1)[-1])  # a data URL's base64
            else:
                return self.reply({"error": "no such route"}, 404)
            if body.get("worker") in STORE.read():
                push.advance(APP, body["worker"])  # what the action changed goes out now, not at the next pass
            self.reply(out if isinstance(out, dict) else {"ok": True})
        except (ValueError, KeyError, RuntimeError) as e:
            self.reply({"error": str(e)}, 400)

    def log_message(self, *a) -> None:
        pass


def start_supervisor() -> None:
    try:
        SUP.call("status", timeout=2)
    except (OSError, RuntimeError):
        STATE.mkdir(exist_ok=True)
        with open(STATE / "agentd.log", "a") as log:  # its own session: it outlives the board
            subprocess.Popen([sys.executable, str(HERE.parent / "agentd.py")], stdout=log, stderr=log, start_new_session=True)
        for _ in range(100):
            time.sleep(0.1)
            try:
                SUP.call("status", timeout=2)
                return
            except (OSError, RuntimeError):
                pass


if __name__ == "__main__":
    start_supervisor()
    threading.Thread(target=push.run, args=(lambda: APP, 1.0), daemon=True).start()
    print(f"acppool's example board: http://localhost:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
