"""Pushing work to the pool's agents: `advance` sends an idle agent what comes next, `deliver` a message at once.

What a job is, and when it ends, is the app's: it says so through an `App`, whose every default is the simplest (a job
is one turn, each its own run, its brief its name). The pool's job fields this module reads and writes: `brief`,
`taken` (when it was sent), `await` (held for the human's next message), `cleared` (its session was cleared while
it held the job: said once, in the prompt it is sent again with) and `before` (what the app snapshot of its tree before
the first attempt). A worker's `run` is the run its session holds."""

import contextlib
import sys
import threading
import uuid
from pathlib import Path
from typing import Callable, Protocol

from acppool import pool
from acppool.pool import Store

SEP = "\n\n---\n\n"  # between a job prompt's preamble, its brief and the human's words sent with it
RECOMPACT = 20 * 60  # seconds: after a compaction, the next waits at least this long
COMPACT = "/compact"  # what compacts an agent whose supervisor is older than `Kind.compact` and does not say


class Gate:
    """The lock the push takes. One advance of a worker at a time, so two never send one agent two prompts, and any
    number of workers at once, so an agent slow to answer holds only itself. Taken whole (`with LOCK:`), it waits for
    the advances under way and keeps every other out: for an app that must know no job starts meanwhile."""

    def __init__(self):
        self.changed = threading.Condition()
        self.advancing: set[str] = set()
        self.whole, self.waiting = False, 0

    def __enter__(self) -> "Gate":
        with self.changed:
            self.waiting += 1  # those who take it whole go first: the advances never all stop by themselves
            try:
                while self.whole or self.advancing:
                    self.changed.wait()
            finally:
                self.waiting -= 1
            self.whole = True
        return self

    def __exit__(self, *exc) -> None:
        with self.changed:
            self.whole = False
            self.changed.notify_all()

    @contextlib.contextmanager
    def worker(self, name: str):
        with self.changed:
            while self.whole or self.waiting or name in self.advancing:
                self.changed.wait()
            self.advancing.add(name)
        try:
            yield
        finally:
            with self.changed:
                self.advancing.discard(name)
                self.changed.notify_all()


LOCK = Gate()
PICKING = threading.Lock()  # one worker at a time takes from its queue: an app's judge may look at what the others hold


class Supervisor(Protocol):
    def call(self, op: str, **args) -> dict:
        """Forward to client.call, including dispatch IDs and the local before_reset callback."""

    def agents(self) -> dict[str, dict]: ...


class App:
    """What the app decides about its jobs. Subclass it, and override what differs."""

    home = "the pool"  # where the human's messages come from, and where a job goes back to, in the agents' and the log's words

    def __init__(self, store: Store, supervisor: Supervisor):
        self.store, self.supervisor = store, supervisor

    def message(self, text: str) -> str:
        """A message from the human, as the agent reads it."""
        return f"Message from {self.home}: {text}"

    def judge(self, item: dict) -> str:
        """A queued item, at its turn: "take" it, "keep" it for later, or "drop" it."""
        return "take"

    def brief(self, item: dict, worker: str) -> str:
        """The prompt a job is sent with, written when it is taken from the queue."""
        return item["name"]

    def job_over(self, job: dict, worker: str) -> bool:
        """Whether a job it was sent is over, once its turn ended by itself: not asked of a turn cancelled, cut off
        or failed, which leaves the job open."""
        return True

    def finish_on_error(self, job: dict, worker: str, error: str) -> bool:
        """Whether this adapter error completes the job. By default the human can retry or end it."""
        return False

    def run_of(self, job: dict) -> str:
        """The run a job belongs to: jobs of one run share a session, a job of another begins a fresh one."""
        return job["name"]

    def resumable(self, job: dict, worker: str) -> dict | None:
        """An earlier session to take the job up in, as `acppool.sessions.resumable` finds one; none by default."""
        return None

    def resumed(self, job: dict) -> str:
        """What a brief begins with in a session taken up again."""
        return ""

    def preamble(self, worker: str) -> str:
        """What each job's prompt begins with, before its brief: the app's standing instructions."""
        return ""

    def snapshot(self, w: dict) -> dict | None:
        """The worker's tree before a job's first attempt, kept with the job, so a reset can undo only the attempt's."""
        return None

    def marks(self, worker: str, preamble: str) -> dict:
        """Fields to set on the worker once a job is sent."""
        return {}

    def compact_at(self) -> int:
        """The share of its context, in percent, past which a worker is compacted between jobs; 0 never."""
        return 0

    def cleared(self, job: dict) -> str:
        """What a job's brief begins with when the worker's context was cleared while it held the job."""
        return "Your context was cleared while you held this job. Check where it stands, then carry on.\n\n"

    def interrupted(self, job: dict, worker: str) -> str:
        """What a worker is sent when the turn it ran on its job was cut off (a crash, a restart, a session that could not
        be resumed); "" leaves it stopped, for the human to carry it on."""
        return ""

    def undo(self, worker: str, w: dict) -> tuple[str, str]:
        """A reset's undoing of the attempt at the worker's job (its files, its item's state); what was undone, as the
        record says it and as the reply does, each "; "- or ", "-led. Nothing by default."""
        return "", ""

    def give_back(self, worker: str, job: dict) -> None:
        """A job taken back from the worker: what that means for its item (open again, held by nobody)."""

    def ending(self, job: dict | None, worker: str) -> str:
        """What ending the worker's job ends, in words; a ValueError where the human cannot end it."""
        if not job:
            raise ValueError(f"{worker} holds no job")
        return job["name"]

    def record(self, action: str, worker: str, text: str, item: dict | None = None) -> None:
        """What was done: by the push (skip, assign from the queue, woken, compact, resume, clear) or the human's
        controls (assign, queue, message, answer, clear, withdraw, reset, end, hold, takeback, drop, permit, ...). The
        item a queue records carries its place in the queue."""


def context(a: dict) -> dict:
    """How full an agent's context is, as it last reported."""
    u = a.get("usage") or {}
    if not u.get("size") or u.get("used") is None:
        return {}
    return {"used": u["used"], "window": u["size"], "pct": round(100 * u["used"] / u["size"])}


def send(app: App, name: str, text: str, job: dict | None = None, *, session: str | None = None,
         dispatch: str | None = None) -> bool:
    """A prompt to an idle agent, naming the job it carries; False when it cannot take one now (busy, starting, or
    no supervisor). With a dispatch ID the supervisor takes it once: sent again after an acknowledgment was lost, it is
    acknowledged and not run twice."""
    try:
        app.supervisor.call("prompt", name=name, text=text, **({"job": job} if job else {}),
                            **({"session": session} if session else {}), **({"dispatch": dispatch} if dispatch else {}))
        return True
    except RuntimeError:
        return False


def deliver(app: App, name: str, text: str) -> None:
    """A message from the app: into the turn it runs, or, idle, as its next prompt; kept while it cannot be reached."""
    a = app.supervisor.agents().get(name) or {}
    if a.get("state") in ("busy", "asking"):
        try:
            app.supervisor.call("steer", name=name, text=app.message(text))
            return
        except RuntimeError:
            pass
    pool.message(app.store, name, text)
    advance(app, name)


def tail(path: str, cwd: str, lines: int = 30) -> str:
    """The last lines of a run's output file, a path given relative to the agent's folder or with ~."""
    if not path:
        return ""
    f = Path(cwd, Path(path).expanduser())
    try:
        with f.open("rb") as h:
            h.seek(max(0, f.stat().st_size - 6000))
            text = h.read().decode(errors="replace")
    except OSError:
        return f"(its output, {path}, cannot be read)"
    return "\n".join(text.splitlines()[-lines:]).strip() or f"({path} is empty)"


def woken(w: dict) -> str:
    r = w["waiting"]
    out = tail(r.get("output", ""), w.get("cwd", ""))
    return (f"Your run ended: {r['what']} (process {r['pid']}, started {r['at'][11:16]})."
            + (f" The end of {r['output']}:\n```\n{out}\n```" if r.get("output") else "")
            + "\nCheck its result and carry on with your job.")


def compact_due(app: App, w: dict) -> bool:
    """Whether to compact the worker before its next job: asked for, or past the share set; never one whose agent
    has no way to (`Kind.compact`)."""
    a = app.supervisor.agents().get(w["name"]) or {}
    if not a.get("compact", COMPACT):
        return False
    if w.get("compactDue"):
        return True
    auto, last = app.compact_at(), w.get("compactedAt")
    pct = context(a).get("pct", 0)
    recent = last and pool.age(last) < RECOMPACT
    return bool(auto) and pct >= auto and not recent


def next_from_queue(app: App, me: str) -> bool:
    """A member back for more takes the first queued item the app takes now, its brief written now; one it keeps
    waits its turn in the queue, one it drops leaves it."""
    worker = app.store.read()[me]
    queue = worker.get("queue", [])
    if worker["job"] or worker.get("held") or not queue:
        return False
    item, dropped, kept = pool.select(queue, app.judge)
    if not item and not dropped:
        return False
    if item:
        brief = item.get("brief") or app.brief(item, me)
    with app.store.changing() as members:
        current = pool.member(members, me)
        if current["job"] or current.get("held") or current.get("queue") != queue:
            return False  # a control changed the queue while the app prepared the brief
        current["queue"] = kept
        if item:
            current["job"] = {**item, "at": pool.stamp(), "brief": brief}
    for x in dropped:
        app.record("skip", me, "closed or taken before its turn", x)
    if item:
        app.record("assign", me, "from its queue", item)
    return item is not None


def _acknowledge(worker: dict, ids: set[str]) -> None:
    worker["inbox"] = [m for m in worker["inbox"] if m.get("id") not in ids]


def _batch(app: App, name: str) -> tuple[str, list[dict]]:
    """The messages one prompt carries, and its dispatch ID: those of a prompt prepared before and not acknowledged,
    the same again; else all that are kept, marked with a new ID before they are sent."""
    with app.store.changing() as members:
        inbox = pool.member(members, name)["inbox"]
        dispatch = next((m["dispatch"] for m in inbox if m.get("dispatch")), None)
        if dispatch:
            return dispatch, [m for m in inbox if m.get("dispatch") == dispatch]
        dispatch = uuid.uuid4().hex
        for m in inbox:
            m.setdefault("id", uuid.uuid4().hex)
            m["dispatch"] = dispatch
        return dispatch, list(inbox)


def advance(app: App, name: str) -> str:
    """Send an idle agent what comes next, in this order: the answer to its question, the messages kept for it, the
    end of a run it waits on, a turn cut off carried on (`App.interrupted`), a compaction that is due, and its next job. A job of another run begins a fresh session,
    or takes up an earlier one the app finds for it. A job not over when its turn ended stays, and so does one whose
    turn was cancelled or failed: the human decides.
    Returns what it sent, "" for nothing."""
    with LOCK.worker(name):
        a = app.supervisor.agents().get(name)
        w = app.store.read().get(name)
        if not w or not a or a.get("state") != "idle" or a.get("permission"):
            return ""
        if w["job"] and w["job"].get("_dispatch"):
            if w.get("held"):
                return ""
            return _deliver_job(app, name, w["job"]["_dispatch"])
        job = w["job"]
        stop = (a.get("turn") or {}).get("stop")
        if job and job.get("taken") and stop == "error":
            if not job.get("ended") and not app.finish_on_error(job, name, (a.get("turn") or {}).get("error") or a.get("error") or ""):
                return ""  # queued messages and wake-ups must not complete the failed job
            pool.finish(app.store, name)
            w = app.store.read()[name]
        q = w["question"]
        if q and q["answer"] is None:
            return ""
        if q:
            if q.get("parts"):
                on = f' on "{q["text"]}"' if q["text"] else ""
                said = f"Your questions{on}, answered in their order:\n{q['answer']}"
            else:
                said = f'The answer to your question "{q["text"]}": {q["answer"]}'
            if send(app, name, said, session=a.get("session"), dispatch=f"answer-{q.get('id') or q['at']}"):
                with app.store.changing() as members:
                    current = members.get(name)
                    if current and current["question"] == q:
                        current["question"] = None
                return "answer"
            return ""
        if w["inbox"]:
            if any("id" not in m for m in w["inbox"]):
                with app.store.changing() as members:
                    inbox = pool.member(members, name)["inbox"]
                    for message in inbox:
                        if "id" not in message:
                            message["id"] = uuid.uuid4().hex
                    w["inbox"] = list(inbox)
                if not w["inbox"]:
                    return ""
            if w["job"] and w["job"].get("await") and not w.get("held"):  # after a clear: the job goes with what you said
                return send_job(app, name, w, w["job"], "\n\n".join(app.message(m["text"]) for m in w["inbox"]))
            dispatch, batch = _batch(app, name)
            if batch and send(app, name, "\n\n".join(app.message(m["text"]) for m in batch), dispatch=dispatch):
                with app.store.changing() as members:
                    _acknowledge(members[name], {m["id"] for m in batch})
                return "messages"
            return ""
        if w.get("waiting"):  # a run in the background: nothing else until its process ends
            if not pool.run_over(w):
                return ""
            if send(app, name, woken(w), dispatch=f"woken-{w['waiting']['pid']}-{w['waiting']['at']}"):
                pool.mark(app.store, name, "waiting", None)
                app.record("woken", name, f"its run ended: {w['waiting']['what']}")
                return "woken"
            return ""
        job = w["job"]
        if job and job.get("taken") and stop == "interrupted" and not job.get("ended"):  # never a job's end
            if (text := app.interrupted(job, name)) and send(app, name, text, {"kind": job["kind"], "name": job["name"],
                                                                          "run": w.get("run") or app.run_of(job)}):
                app.record("resume", name, "its turn was cut off; carried on", job)
                return "resume"
            return ""
        if job and job.get("taken") and stop == "cancelled" and not job.get("ended"):
            return ""  # the human stopped the turn, not the job: theirs to carry on, take back or end
        if not job and not w.get("queue") and not compact_due(app, w):
            return ""
        if job and job.get("taken"):
            if not job.get("ended") and not app.job_over(job, name):
                return ""
            pool.finish(app.store, name)
            w = app.store.read()[name]
        if w.get("held"):
            return ""
        if not w["job"] and compact_due(app, w):
            # its ID holds until this compaction is marked, so one whose mark was lost is not run again
            if send(app, name, a.get("compact", COMPACT), dispatch=f"compact-{a.get('session')}-{w.get('compactedAt') or ''}"):
                with app.store.changing() as members:
                    pool.member(members, name).update(compactDue=False, compactedAt=pool.stamp())
                ctx = context(a)
                app.record("compact", name, "between jobs" + (f", at {ctx['pct']}% of its context" if ctx else ""))
                return "compact"
            return ""
        if not w["job"]:
            with PICKING:
                if not next_from_queue(app, name):
                    return ""
            w = app.store.read()[name]
        job = w["job"]
        if not job or job.get("await"):  # one held through a clear waits for the human's next message
            return ""
        return send_job(app, name, w, job)


def run(app: Callable[[], App], every: float = 2.0, stop: threading.Event | None = None,
        on_error: Callable[[Exception], None] | None = None) -> None:
    """The push, until stop is set: every few seconds each member is advanced, one after another, with an app made
    fresh for it (so what the app reads is never stale). A member whose agent is slow to answer is not waited for past
    the pause: the others go on, and it is passed over until its advance returns. An error is reported and the push
    goes on; it runs in a thread of its own:

        threading.Thread(target=push.run, args=(lambda: MyApp(store, supervisor),), daemon=True).start()
    """
    stop = stop or threading.Event()
    report = on_error or (lambda error: print(f"advance: {error}", file=sys.stderr))
    under_way: dict[str, threading.Thread] = {}

    def one(name: str) -> None:
        try:
            advance(app(), name)
        except Exception as e:
            error = RuntimeError(f"worker {name}: {e}")
            error.__cause__ = e
            report(error)

    while not stop.wait(every):
        try:
            names = app().store.read()
        except Exception as e:
            report(e)
            continue
        for name in names:
            if name in under_way and under_way[name].is_alive():
                continue
            under_way[name] = threading.Thread(target=one, args=(name,), daemon=True)
            under_way[name].start()
            under_way[name].join(every)
        under_way = {n: t for n, t in under_way.items() if t.is_alive()}


def send_job(app: App, name: str, w: dict, job: dict, said: str = "") -> str:
    """The job's brief to the agent, after a fresh session or an earlier one the app finds, where its run changes; with
    said, the human's messages after it, in the same prompt. Returns "job", or "" when it could not be sent."""
    run, brief = app.run_of(job), (app.cleared(job) if job.get("cleared") else "") + job["brief"]
    head = app.preamble(name)
    before = app.snapshot(w) if "before" not in job else None
    marks = dict(app.marks(name, head))
    if w.get("run") != run:
        again = app.resumable(job, name)
        try:
            if again:
                app.supervisor.call("resume", name=name, session=again["session"], run=run)
                app.record("resume", name, f"the session {job['name']} was worked in, {again['at'][:16].replace('T', ' ')}")
                brief = app.resumed(job) + brief
        except RuntimeError:
            again = None
        try:
            if not again and w.get("run"):
                app.supervisor.call("reset", name=name, why="run", run=run)
                app.record("clear", name, f"a fresh session for {run}")
        except RuntimeError:
            return ""
    dispatch = {
        "id": uuid.uuid4().hex,
        "text": (head + SEP if head else "") + brief + (SEP + said if said else ""),
        "job": {"kind": job["kind"], "name": job["name"], "run": run, **({"mode": job["mode"]} if job.get("mode") else {})},
        "marks": marks, "before": before,
        "messages": [m["id"] for m in w["inbox"]] if said else [],
    }
    with app.store.changing() as members:
        current = members.get(name)
        if not current or current["job"] != job or current.get("held"):
            return ""
        current["job"]["_dispatch"] = dispatch
    return _deliver_job(app, name, dispatch)


def _deliver_job(app: App, name: str, dispatch: dict) -> str:
    """Retry the exact prepared prompt until the supervisor acknowledges its dispatch ID."""
    try:
        app.supervisor.call("prompt", name=name, text=dispatch["text"], job=dispatch["job"], dispatch=dispatch["id"])
    except RuntimeError:
        return ""
    with app.store.changing() as members:
        w = members.get(name)
        job = w["job"] if w else None
        if w and job and (job.get("_dispatch") or {}).get("id") == dispatch["id"]:
            del job["_dispatch"]
            job["taken"], w["run"] = pool.stamp(), dispatch["job"]["run"]
            job.pop("await", None)
            job.pop("cleared", None)
            if dispatch["before"] is not None:
                job.setdefault("before", dispatch["before"])
            w.update(dispatch["marks"])
            _acknowledge(w, set(dispatch["messages"]))
    return "job"
