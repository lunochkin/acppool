"""The worker pool: the app's record of each agent it started, its job, its queue, its question and the messages
not delivered yet. The agent itself runs under the supervisor (`acppool.supervisor`), which says whether it is idle,
busy or asking a permission; `acppool.push` sends it what comes next. A job is the app's: a kind and a name, and any
other field the app gives it, carried as given.

The pool lives in a `Store`: anything that reads it whole and changes it in one transaction. `SqliteStore` keeps it in
a file of its own, `JsonStore` in a JSON file, `MemoryStore` in the process; an app with a database of its own writes one over it."""

import contextlib
import copy
import datetime
import fcntl
import json
import random
import sqlite3
import subprocess
import threading
import uuid
from pathlib import Path
from typing import ContextManager, Iterator, Protocol

NAMES = ["ada", "basil", "cleo", "dax", "edda", "finn", "gus", "hana", "ivo", "juno", "kai", "lumi"]


class Store(Protocol):
    def read(self) -> dict[str, dict]:
        """Every member, by name."""

    def changing(self) -> ContextManager[dict[str, dict]]:
        """The pool as one dict to change, written back when the block ends, in the transaction that read it; nothing
        written when it raises."""


class MemoryStore:
    def __init__(self):
        self.pool: dict[str, dict] = {}
        self.lock = threading.RLock()

    def read(self) -> dict[str, dict]:
        with self.lock:
            return copy.deepcopy(self.pool)

    @contextlib.contextmanager
    def changing(self) -> Iterator[dict[str, dict]]:
        with self.lock:
            pool = copy.deepcopy(self.pool)
            yield pool
            self.pool = pool


class SqliteStore:
    """A table, one row per member, in a SQLite file; each change one transaction, and only the rows it changed."""

    def __init__(self, path: Path, table: str = "pool"):
        self.path, self.table = Path(path), table
        self.ready, self.lock = False, threading.Lock()

    def _prepare(self, conn) -> None:
        """WAL (kept by the file: readers then never wait on a writer) and the table, once, by one thread: a second
        connection setting WAL meanwhile would find the file locked."""
        with self.lock:
            if not self.ready:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute(f"CREATE TABLE IF NOT EXISTS {self.table} (name TEXT PRIMARY KEY, data TEXT NOT NULL)")
                self.ready = True

    @contextlib.contextmanager
    def _opened(self, write: bool):
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            self._prepare(conn)
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def _rows(self, conn) -> dict:
        return {name: json.loads(data) for name, data in conn.execute(f"SELECT name, data FROM {self.table} ORDER BY name")}

    def read(self) -> dict[str, dict]:
        with self._opened(write=False) as conn:
            return self._rows(conn)

    @contextlib.contextmanager
    def changing(self) -> Iterator[dict[str, dict]]:
        with self._opened(write=True) as conn:
            before = self._rows(conn)
            pool = copy.deepcopy(before)
            yield pool
            conn.executemany(f"DELETE FROM {self.table} WHERE name = ?", [(n,) for n in before if n not in pool])
            conn.executemany(f"INSERT OR REPLACE INTO {self.table} (name, data) VALUES (?, ?)",
                             [(n, json.dumps(w)) for n, w in pool.items() if before.get(n) != w])


class JsonStore:
    """One JSON file, locked for each change (POSIX `flock`), so every process can open it; written whole, and only
    when it changed."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self) -> dict[str, dict]:
        try:
            return json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    @contextlib.contextmanager
    def changing(self) -> Iterator[dict[str, dict]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            before = self.read()
            pool = copy.deepcopy(before)
            yield pool
            if pool != before:
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(pool, indent=1))
                tmp.replace(self.path)


def now() -> str:
    """Local time without its offset, as `sessions` gives a turn's: what an app stamps its own events with, to set
    them beside a thread."""
    return datetime.datetime.now().isoformat(timespec="seconds")


def stamp() -> str:
    """When the pool writes a record: local time with its offset, so it is the same moment read in another zone or
    after the clocks change."""
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def when(at: str) -> datetime.datetime:
    """A stamp as a moment. One without an offset is local time: the pool's records before they carried one, an app's own."""
    t = datetime.datetime.fromisoformat(at)
    return t if t.tzinfo else t.astimezone()


def age(at: str) -> float:
    return (datetime.datetime.now(datetime.timezone.utc) - when(at)).total_seconds()


def member(pool: dict, name: str) -> dict:
    if name not in pool:
        raise ValueError(f"{name or 'this agent'} is not in the pool")
    return pool[name]


def join(store: Store, taken: set[str], cwd: str, agent: str = "claude", names: list[str] = NAMES) -> str:
    """A new member, under a name free in the pool and not in `taken`; the supervisor starts its agent."""
    with store.changing() as pool:
        free = [n for n in names if n not in pool and n not in taken]
        if free:
            name = random.choice(free)
        else:
            base, suffix = random.choice(names), len(pool) + 2
            name = f"{base}-{suffix}"
            while name in pool or name in taken:
                suffix += 1
                name = f"{base}-{suffix}"
        pool[name] = {"name": name, "joined": stamp(), "cwd": cwd, "agent": agent, "job": None, "queue": [], "inbox": [],
                      "question": None}
    return name


def mark(store: Store, name: str, key: str, value) -> None:
    with store.changing() as pool:
        member(pool, name)[key] = value


def leave(store: Store, name: str) -> None:
    with store.changing() as pool:
        member(pool, name)
        del pool[name]


def hold(store: Store, name: str, on: bool) -> None:
    """A held worker is pushed no work until released."""
    with store.changing() as pool:
        member(pool, name)["held"] = on


def holders(store: Store, covers) -> list[str]:
    """The workers whose job covers something, as covers(job) says: the app knows what a job holds."""
    return [w["name"] for w in store.read().values() if w["job"] and covers(w["job"])]


def ask(store: Store, name: str, text: str, options: list[str] | None = None, recommend: str | None = None,
        parts: list[dict] | None = None) -> None:
    """A question for the human, or several answered together (`parts`); the agent ends its turn, and
    the answer is its next prompt."""
    with store.changing() as pool:
        w = member(pool, name)
        w["question"] = {"id": uuid.uuid4().hex, "text": text, "at": stamp(), "answer": None, "options": options or [], "recommend": recommend,
                         **({"parts": parts} if parts else {})}


def born(pid: int) -> str:
    """When the process with this pid started, "" when none runs: with it, a pid used again later is not taken for the run."""
    try:
        return subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def wait(store: Store, name: str, pid: int, what: str, output: str = "") -> None:
    """The agent ends its turn on a run in the background; the push wakes it when the process ends."""
    started = born(pid)
    if not started:
        raise ValueError(f"no process {pid} runs: start the run, then call wait with its pid")
    with store.changing() as pool:
        member(pool, name)["waiting"] = {"pid": pid, "born": started, "what": what, "output": output, "at": stamp()}


def run_over(w: dict) -> bool:
    r = w.get("waiting")
    return bool(r and born(r["pid"]) != r["born"])


def answer(store: Store, name: str, text: str, question_id: str) -> None:
    with store.changing() as pool:
        w = member(pool, name)
        if not w["question"] or w["question"]["answer"] is not None:
            raise ValueError(f"{name} has no question waiting")
        if not question_id or question_id != (w["question"].get("id") or w["question"]["at"]):
            raise ValueError(f"{name} is asking a different question")
        w["question"]["answer"] = text


def assign(store: Store, name: str, kind: str, target: str, brief: str, **extra) -> None:
    """The member's job, with the brief it is sent; extra fields the app's, those empty left out."""
    with store.changing() as pool:
        w = member(pool, name)
        if w.get("held"):
            raise ValueError(f"{name} is held; release it first")
        if w["job"]:
            raise ValueError(f"{name} already holds {w['job']['name']}")
        w["job"] = {"kind": kind, "name": target, "brief": brief, "at": stamp(), **{k: v for k, v in extra.items() if v}}


def free(w: dict, a: dict | None = None) -> bool:
    """Free for work given now, rather than queued behind its current job: a member as `workers` gives it, or with its
    agent's record."""
    return not w["job"] and not w.get("held") and (w["status"] if "status" in w else status(w, a or {})) == "idle"


def queue(store: Store, name: str, kind: str, target: str, first: bool = False, at: int | None = None, **extra) -> int:
    """Work for after the member's current job; with first, ahead of the rest, or at a given place. Returns its
    place, from 1. Extra fields the app's, those empty left out. Whether the item keeps the session is its run's
    say (`push.App.run_of`), not the queue's."""
    with store.changing() as pool:
        w = member(pool, name)
        q = w.setdefault("queue", [])
        if any(x["kind"] == kind and x["name"] == target for x in q) or (w["job"] and w["job"]["name"] == target):
            raise ValueError(f"{name} already has {target}")
        item = {"kind": kind, "name": target, "at": stamp(), **{k: v for k, v in extra.items() if v}}
        if first:
            at = 0
        if at is not None:
            q.insert(at, item)
            return at + 1
        q.append(item)
        return len(q)


def unqueue(store: Store, name: str, target: str) -> None:
    with store.changing() as pool:
        w = member(pool, name)
        w["queue"] = [x for x in w.get("queue", []) if x["name"] != target]


def reorder(store: Store, name: str, target: str, before: str | None) -> None:
    """Move a queued item to just before another, or to the end with none."""
    with store.changing() as pool:
        w = member(pool, name)
        q = w.get("queue", [])
        item = next((x for x in q if x["name"] == target), None)
        if item is None:
            raise ValueError(f"{name} has no {target} queued")
        rest = [x for x in q if x is not item]
        at = next((k for k, x in enumerate(rest) if x["name"] == before), None) if before else len(rest)
        if at is None:
            raise ValueError(f"{name} has no {before} queued")
        w["queue"] = rest[:at] + [item] + rest[at:]


def cut(store: Store, name: str, target: str) -> list[dict]:
    """Take an item out of the member's queue with everything after it. Returns what was removed."""
    with store.changing() as pool:
        w = member(pool, name)
        q = w.get("queue", [])
        i = next((k for k, x in enumerate(q) if x["name"] == target), None)
        if i is None:
            raise ValueError(f"{name} has no {target} queued")
        w["queue"], gone = q[:i], q[i:]
    return gone


def drop_job(store: Store, name: str) -> None:
    """A job given and not sent yet goes back, to be given elsewhere."""
    with store.changing() as pool:
        w = member(pool, name)
        if w["job"] and not w["job"].get("taken"):
            w["job"] = None


def finish(store: Store, name: str) -> dict | None:
    """The job it was sent is over. Returns it. Its run, set when it was sent, stays: the session's."""
    with store.changing() as pool:
        w = member(pool, name)
        job = w["job"] if w["job"] and w["job"].get("taken") else None
        if job:
            w["job"] = None
        return job


def pick(store: Store, name: str, judge) -> tuple[dict | None, list[dict]]:
    """The first queued item judge says to take, when the member holds no job.
    judge(item) is "take", "keep" (not yet: its needs are open) or "drop" (closed
    or taken meanwhile). Returns the item, and the items dropped."""
    with store.changing() as pool:
        w = member(pool, name)
        if w["job"]:
            return None, []
        chosen, dropped, w["queue"] = select(w.get("queue", []), judge)
        return chosen, dropped


def select(queue: list[dict], judge) -> tuple[dict | None, list[dict], list[dict]]:
    kept, dropped, chosen = [], [], None
    for item in queue:
        verdict = "keep" if chosen else judge(item)
        if verdict == "take":
            chosen = item
        elif verdict == "drop":
            dropped.append(item)
        else:
            kept.append(item)
    return chosen, dropped, kept


def inbox_message(text: str) -> dict:
    return {"id": uuid.uuid4().hex, "text": text, "at": stamp()}


def message(store: Store, name: str, text: str) -> None:
    """A message kept until it can be delivered (`push.deliver` sends it at once when it can)."""
    with store.changing() as pool:
        member(pool, name)["inbox"].append(inbox_message(text))


def replied(w: dict, a: dict) -> bool:
    """Its turn on a job it holds ended on its own words, with no question, report or run of its own: it waits for the
    human's reply. A turn that answered the human while a run goes on counts; the one that started the run does not."""
    t = a.get("turn") or {}
    if not (w["job"] and w["job"].get("taken")) or t.get("stop") != "end_turn" or not t.get("began"):
        return False
    return not w.get("waiting") or when(t["began"]) > when(w["waiting"]["at"])


def status(w: dict, a: dict | None) -> str:
    """What the worker is doing, from the pool's record and its agent's record in the supervisor (None: it has none)."""
    if not a:
        return "gone"
    state = a.get("state")
    if state == "failed":
        return "failed"
    if state in ("starting", "crashed", "switching"):
        return "starting"
    if a.get("permission"):
        return "approve"
    if state == "idle" and w["job"] and w["job"].get("taken") and (a.get("turn") or {}).get("stop") == "error":
        return "stopped"
    if w["question"]:
        return "asking" if w["question"]["answer"] is None else "answered"
    if state == "busy":
        return "working" if w["job"] else "reading"
    if replied(w, a):
        return "replied"
    if w.get("waiting"):  # before the hold: a hold keeps new jobs away, and a run is no job; the wake still comes
        return "running"
    if w.get("held"):
        return "held"
    if w["job"]:
        return "stopped" if w["job"].get("taken") else "cleared" if w["job"].get("await") else "assigned"
    return "idle"


def workers(store: Store, known: dict[str, dict]) -> list[dict]:
    """Each member with its agent's record (`agent` stays its kind) and its status, from the supervisor's agents."""
    return sorted(({**w, "live": known.get(w["name"]), "status": status(w, known.get(w["name"]) or {})}
                   for w in store.read().values()), key=lambda w: when(w["joined"]))
