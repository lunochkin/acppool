"""The human's controls over a worker: give it work, talk to it, answer it, clear, reset, hold, take its job back
or drop it.
Each records what it did through the app and moves the worker on (`push.advance`). A refusal is a ValueError, worded
for the human, the supervisor's included."""

import time

from acppool import pool, push
from acppool.push import App


def supervisor(app: App, op: str, **args) -> dict:
    try:
        return app.supervisor.call(op, **args)
    except RuntimeError as e:
        raise ValueError(str(e)) from None


def _member(app: App, name: str) -> dict:
    w = app.store.read().get(name)
    if not w:
        raise ValueError(f"no worker {name}")
    return w


def _status(app: App, w: dict) -> str:
    return pool.status(w, app.supervisor.agents().get(w["name"]))


def _running(app: App, name: str) -> bool:
    return (app.supervisor.agents().get(name) or {}).get("state") in ("busy", "asking")


def _started(app: App, name: str, job: dict) -> bool:
    """Whether the job's prompt reached its agent: acknowledged, or prepared and the one its agent's latest turn is of."""
    sent = (job.get("_dispatch") or {}).get("id")
    turn = (app.supervisor.agents().get(name) or {}).get("turn") or {}
    return bool(job.get("taken")) or (bool(sent) and turn.get("dispatch") == sent)


def _stop_turn(app: App, name: str) -> None:
    """A turn running cancelled, and its end waited for."""
    if _running(app, name):
        supervisor(app, "cancel", name=name)
        for _ in range(60):
            if (app.supervisor.agents().get(name) or {}).get("state") == "idle":
                break
            time.sleep(0.25)
        else:
            raise ValueError(f"{name} did not stop within 15 seconds")


def give(app: App, name: str, item: dict, why: str = "", said: str = "") -> int:
    """An item for the worker: its job now when it is free, else queued. Its brief is the item's own, else the app's.
    Returns its place in the queue, 0 when given now. why says how it came; said, "; "-led, what the human added."""
    w = _member(app, name)
    extra = {k: v for k, v in item.items() if k not in ("kind", "name", "brief", "at")}
    if pool.free(w, app.supervisor.agents().get(name)):
        pool.assign(app.store, name, item["kind"], item["name"], item.get("brief") or app.brief(item, name), **extra)
        app.record("assign", name, (why + said).lstrip("; "), item)
        push.advance(app, name)
        return 0
    if _status(app, w) == "gone":
        raise ValueError(f"{name} is gone; its session ended")
    if item.get("brief"):
        extra["brief"] = item["brief"]
    place = pool.queue(app.store, name, item["kind"], item["name"], **extra)
    app.record("queue", name, (why + ", " if why else "") + f"{place} in its queue{said}", {**item, "place": place})
    return place


def move(app: App, name: str, item: str, to: str) -> str:
    """A queued item, or a job given and not sent yet, to another worker."""
    known = app.supervisor.agents()
    snapshot = app.store.read()
    src = pool.member(snapshot, name)
    dst = snapshot.get(to)
    if to == name or not dst or not known.get(to):
        raise ValueError(f"no worker {to} to move it to")
    from_job = bool(src["job"] and src["job"]["name"] == item)
    found = src["job"] if from_job else next((x for x in src["queue"] if x["name"] == item), None)
    if found is None:
        raise ValueError(f"{name} does not hold {item}")
    if from_job and (found.get("taken") or found.get("_dispatch")):
        raise ValueError(f"{name} has started {item}; stop it first, then give it")
    fields = ("at", "taken", "await", "cleared", "before", "ended") if from_job else ("at",)
    moved = {k: v for k, v in found.items() if k not in fields}
    immediate = pool.free(dst, known[to])
    brief = (moved.get("brief") or app.brief(moved, to)) if immediate else None
    with app.store.changing() as members:
        src, dst = pool.member(members, name), pool.member(members, to)
        if from_job:
            if src["job"] != found:
                raise ValueError(f"{name}'s job changed during the move")
            src["job"] = None
        else:
            if found not in src["queue"]:
                raise ValueError(f"{name}'s queue changed during the move")
            src["queue"].remove(found)
        if (dst["job"] and dst["job"]["name"] == item) or any(
            q["kind"] == moved["kind"] and q["name"] == item for q in dst["queue"]
        ):
            raise ValueError(f"{to} already has {item}")
        moved["at"] = pool.stamp()
        if immediate and pool.free(dst, known[to]):
            dst["job"] = {**moved, "brief": brief}
            place = 0
        else:
            dst["queue"].append(moved)
            place = len(dst["queue"])
    if place:
        app.record("queue", to, f"moved from {name}, {place} in its queue", {**moved, "place": place})
    else:
        app.record("assign", to, f"moved from {name}", moved)
        push.advance(app, to)
    app.record("unqueue", name, f"{item}, moved to {to}")
    push.advance(app, name)  # its job moved away: the next queued item goes to it
    return f"{item}: moved from {name} to {to}"


def unqueue_one(app: App, name: str, item: str) -> None:
    pool.unqueue(app.store, name, item)
    app.record("unqueue", name, item)


def reorder(app: App, name: str, item: str, before: str | None) -> int:
    """A queued item moved before another, or to the end (before None). Returns its new place, from 1."""
    pool.reorder(app.store, name, item, before)
    place = 1 + [x["name"] for x in _member(app, name).get("queue", [])].index(item)
    app.record("requeue", name, f"{item}, now {place}")
    return place


def unqueue(app: App, name: str, item: str) -> None:
    """The item out of the queue, and everything after it."""
    gone = pool.cut(app.store, name, item)
    app.record("unqueue", name, item + (f" and the {len(gone) - 1} after it" if len(gone) > 1 else ""))


def answer(app: App, name: str, text: str, question_id: str) -> None:
    text = text.strip()
    if not text:
        raise ValueError("nothing to say")
    pool.answer(app.store, name, text, question_id)
    app.record("answer", name, text)
    push.advance(app, name)


def say(app: App, name: str, text: str) -> None:
    text = text.strip()
    if not text:
        raise ValueError("nothing to say")
    _member(app, name)
    push.deliver(app, name, text)
    app.record("message", name, text)


def carry_on(app: App, name: str, text: str = "") -> None:
    """A worker stopped on its job, or waiting on a run: tell it to carry on now."""
    w = app.store.read().get(name) or {}
    r, job = w.get("waiting"), w.get("job") or {}
    text = text.strip() or (f"Check on your run now: {r['what']}. If it still runs, call `wait` again and end your turn." if r
                            else "Go ahead with your job." if job.get("await") else "Carry on with your job.")
    live = app.supervisor.agents().get(name) or {}
    if job.get("taken") and live.get("state") == "idle" and (live.get("turn") or {}).get("stop") == "error":
        with app.store.changing() as members:
            current = pool.member(members, name)
            if current["job"] != job:
                raise ValueError(f"{name}'s job changed before retry")
            current["job"].pop("taken")
            current["job"]["await"] = True
            current.update(question=None, waiting=None)
            current["inbox"].append(pool.inbox_message(text))
        app.record("message", name, text)
        push.advance(app, name)
        return
    if r:
        pool.mark(app.store, name, "waiting", None)
    push.deliver(app, name, text)
    app.record("message", name, text)


def compact(app: App, name: str) -> str:
    """Compact now, between jobs, or after its current job."""
    w = _member(app, name)
    live = app.supervisor.agents().get(name) or {}
    if not (command := live.get("compact", push.COMPACT)):
        raise ValueError(f"{name} runs {live.get('agent') or 'an agent'} that has no compaction")
    if _status(app, w) == "idle" and not w["job"]:
        supervisor(app, "prompt", name=name, text=command)
        pool.mark(app.store, name, "compactedAt", pool.stamp())
        app.record("compact", name, f"asked from {app.home}, between jobs")
        return f"{name}: compacting now"
    pool.mark(app.store, name, "compactDue", True)
    app.record("compact", name, "to be compacted after its current job")
    return f"{name}: compacts after its current job"


def clear(app: App, name: str) -> None:
    """A fresh session: a turn running is cancelled first, a question it waits on withdrawn; a job it held waits for the
    human's next message, which it is sent with, to carry on from where it stands."""
    w = _member(app, name)
    _stop_turn(app, name)
    withdrawn = None

    def withdraw():
        nonlocal withdrawn
        with app.store.changing() as members:
            current = pool.member(members, name)
            withdrawn, current["question"] = current["question"], None

    supervisor(app, "reset", name=name, why="clear", run=w.get("run") or "", before_reset=withdraw)
    app.record("clear", name, "")
    with app.store.changing() as members:
        current = pool.member(members, name)
        job = current["job"]
        if job and (job.get("taken") or job.get("_dispatch")):
            job.pop("taken", None)
            job.pop("_dispatch", None)
            job["await"] = job["cleared"] = True
    if withdrawn:
        app.record("withdraw", name, "it went with the cleared session")
    push.advance(app, name)


def reset(app: App, name: str) -> str:
    """The worker back to a clean start and its job back to the app: a turn running cancelled, a question withdrawn,
    the app's undoing of the attempt (`App.undo`), its queue emptied, a fresh session."""
    w = app.store.read().get(name)
    if not w or not w["job"]:
        raise ValueError(f"{name} holds no job")
    job = w["job"]
    _stop_turn(app, name)
    undone = None

    def undo():
        nonlocal undone
        current = _member(app, name)
        if current["job"] != job:
            raise ValueError(f"{name}'s job changed before reset")
        undone = app.undo(name, current)
        pool.mark(app.store, name, "question", None)

    supervisor(app, "reset", name=name, why="reset", before_reset=undo)
    if undone is None:
        raise ValueError("the supervisor did not reserve the worker for undo")
    logged, said = undone
    queued = [x["name"] for x in w.get("queue", [])]
    with app.store.changing() as p:
        m = p[name]
        m.update(job=None, queue=[], waiting=None)
        m.pop("run", None)
        m["question"] = None
    app.record("reset", name, f"{job['name']} back to {app.home}" + (f", its queue emptied ({', '.join(queued)})" if queued else "") + logged)
    push.advance(app, name)
    return f"{name}: reset, {job['name']} back to {app.home}" + said


def end(app: App, name: str) -> str:
    """A job the human ends (`App.ending` says which): over now when the worker is between turns, else once its
    turn ends."""
    w = app.store.read().get(name)
    what = app.ending((w or {}).get("job"), name)
    # under the push's lock for it, so no prompt of the job is on its way: one that reached its agent ends with its
    # turn, acknowledged or not; one that did not goes back unsent
    with push.LOCK.worker(name), app.store.changing() as p:
        if job := pool.member(p, name)["job"]:
            if _started(app, name, job):
                job["ended"] = True
            else:
                p[name]["job"] = None
    app.record("end", name, what)
    push.advance(app, name)
    return f"{name}: {what} ended"


def drop(app: App, name: str) -> str:
    """Its job taken away now, even mid-turn: the job back to the app (`App.give_back`), a question about it withdrawn,
    and a turn running told to stop that work; the worker free for its next."""
    w = app.store.read().get(name)
    if not w or not w["job"]:
        raise ValueError(f"{name} holds no job")
    job = w["job"]
    app.give_back(name, job)
    with push.LOCK.worker(name), app.store.changing() as p:  # a prompt of the job on its way lands first: its turn is then told to stop
        m = p[name]
        m.update(job=None, waiting=None)
        m["question"] = None
    app.record("drop", name, job["name"], job)
    if _running(app, name):
        push.deliver(app, name, f"Your job {job['name']} was dropped. Stop that work and end your turn.")
    else:
        push.advance(app, name)
    return f"{job['name']}: dropped from {name}"


def interrupt(app: App, name: str) -> None:
    """Stop the turn now, and hold it: it gets nothing until released."""
    _member(app, name)
    pool.hold(app.store, name, True)
    if _running(app, name):
        supervisor(app, "cancel", name=name)
    app.record("interrupt", name, "")


def hold(app: App, name: str, on: bool) -> None:
    pool.hold(app.store, name, on)
    app.record("hold" if on else "release", name, "")
    if not on:
        push.advance(app, name)


def takeback(app: App, name: str) -> str:
    """Its job back from a worker whose turn has ended (`App.give_back` says what that means for the job), the worker
    free for its next. Its session keeps what it did."""
    w = app.store.read().get(name)
    if not w or not w["job"]:
        raise ValueError(f"{name} holds no job")
    live = app.supervisor.agents().get(name) or {}
    if live.get("state") in ("busy", "asking", "starting", "switching", "crashed") or live.get("permission"):
        raise ValueError(f"{name} is mid-turn; stop it first, then take its job back")
    job = w["job"]
    if job.get("_dispatch") and live.get("state") == "idle":
        raise ValueError(f"{name} is dispatching its job; wait for acknowledgment before takeback")

    def release_job():
        if _member(app, name)["job"] != job:
            raise ValueError(f"{name}'s job changed before takeback")
        app.give_back(name, job)
        with app.store.changing() as members:
            current = pool.member(members, name)
            if current["job"] != job:
                raise ValueError(f"{name}'s job changed before takeback")
            current.update(job=None, waiting=None, question=None)

    if live.get("state") == "idle":
        supervisor(app, "reserve", name=name, while_idle=release_job)
    else:  # gone or failed: there is no running adapter to reserve
        release_job()
    app.record("takeback", name, "back to open, held by nobody", job)
    push.advance(app, name)
    return f"{job['name']}: taken back from {name}"


def permit(app: App, name: str, option: str) -> None:
    """The human's answer to a permission its agent asks: one of the options it offered."""
    perm = (app.supervisor.agents().get(name) or {}).get("permission")
    if not perm:
        raise ValueError(f"{name} asks no permission")
    chosen = next((o for o in perm["options"] if o["id"] == option), None)
    if not chosen:
        raise ValueError(f"no option {option}")
    supervisor(app, "answer", name=name, option=option)
    app.record("permit", name, f"{chosen.get('name') or chosen['id']}: {perm.get('tool') or ''}".strip(": "))


def remove(app: App, name: str) -> None:
    """The worker out of the pool, its agent stopped; one whose agent is gone already leaves all the same."""
    if name in app.supervisor.agents():
        try:
            supervisor(app, "stop", name=name)
        except ValueError:
            if name in app.supervisor.agents():
                raise
    pool.leave(app.store, name)
    app.record("leave", name, "")

