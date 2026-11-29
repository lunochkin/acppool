"""The supervisor's event logs cut into sessions, and a session folded into its turns. A session begins at its
`session` line, which says why (start, clear, run, lost, resume) and the folder and agent it can be resumed in; a job's
prompt names the job, which is the app's: its name and anything else, as the app sent it. Each log is indexed once,
then only what was appended (the index beside it, in `.index/`), so an app reads one session without its log's whole
history. `turns_since` reads each turn's usage the same way, for an app to keep."""

import datetime
import json
import os
import threading
from pathlib import Path

ISO = "%Y-%m-%dT%H:%M:%S"


def local(at: str) -> str:
    """The supervisor's stamp as local time, to the second, without the offset."""
    return datetime.datetime.fromisoformat(at).astimezone().replace(tzinfo=None).isoformat(timespec="seconds")


def _mark(logs: Path, name: str) -> dict:
    try:
        return json.loads((logs / ".index" / f"{name}.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _keep(logs: Path, name: str, mark: dict) -> None:
    d = logs / ".index"
    d.mkdir(exist_ok=True)
    tmp = d / f"{name}.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(json.dumps(mark))
    tmp.replace(d / f"{name}.json")


def sessions(logs: Path, name: str) -> list[dict]:
    """The worker's sessions, oldest first: each its id, why and when it began, its folder and agent, its byte span in
    the log (`end` None for the one still running) and the jobs prompted in it. A log from before sessions were cut
    begins with one that says nothing of itself."""
    f = logs / f"{name}.jsonl"
    if not f.exists():
        return []
    st = f.stat()
    mark = _mark(logs, name)
    if mark.get("ino") != st.st_ino or st.st_size < mark["offset"]:  # a log made again for a new agent of the same name
        mark = {"offset": 0, "sessions": []}
    size = st.st_size
    if size == mark["offset"]:
        return mark["sessions"]
    with f.open("rb") as fh:
        fh.seek(mark["offset"])
        data = fh.read()
    end = data.rfind(b"\n") + 1  # a line still being written waits for the next read
    out, pos = mark["sessions"], mark["offset"]
    for line in data[:end].split(b"\n")[:-1]:
        at, pos = pos, pos + len(line) + 1
        if not (b'"kind": "session"' in line or b'"kind": "resumed"' in line or (b'"kind": "prompt"' in line and b'"job": {' in line)):
            if not out:
                out.append({"session": "", "why": "", "at": "", "start": at, "end": None, "jobs": []})
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e["kind"] == "session":
            if out:
                out[-1]["end"] = at
            out.append({"session": e.get("session") or "", "why": e.get("why") or ("lost" if e.get("lost") else "clear" if e.get("previous") else "start"),
                        "at": local(e["at"]), "cwd": e.get("cwd", ""), "agent": e.get("agent", ""), "start": at, "end": None, "jobs": []})
            continue
        if not out:
            out.append({"session": "", "why": "", "at": local(e["at"]), "start": at, "end": None, "jobs": []})
        if e["kind"] == "resumed" and not out[-1]["session"]:
            out[-1]["session"] = e.get("session") or ""
        elif e["kind"] == "prompt":
            out[-1]["jobs"].append({**e["job"], "at": local(e["at"])})
    _keep(logs, name, {"ino": st.st_ino, "offset": mark["offset"] + end, "sessions": out})
    return out


def read(logs: Path, name: str, s: dict) -> list[dict]:
    """The events of one session, from its log."""
    f = logs / f"{name}.jsonl"
    with f.open("rb") as fh:
        fh.seek(s["start"])
        data = fh.read(s["end"] - s["start"]) if s["end"] is not None else fh.read()
    if s["end"] is None:
        data = data[:data.rfind(b"\n") + 1]
    out = []
    for line in data.splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def all_sessions(logs: Path) -> list[dict]:
    """Every log's sessions, each with the worker whose log holds it, in the order they began."""
    names = sorted(f.stem for f in logs.glob("*.jsonl")) if logs.exists() else []
    return sorted(({**s, "worker": n} for n in names for s in sessions(logs, n)), key=lambda s: s["at"])


def of_job(logs: Path, name: str) -> list[dict]:
    """The sessions a job, by its name, was prompted in, and those that took them up again later, oldest first."""
    every = all_sessions(logs)
    ids = {s["session"] for s in every if s["session"] and any(j.get("name") == name for j in s["jobs"])}
    return [s for s in every if s["session"] in ids]


def _stretch(s: dict, frm: str | None, to: str | None, events: list[dict]) -> dict:
    return {**s, "from": frm, "to": to, "events": events}


def job_stretches(logs: Path, job: str) -> list[dict]:
    """What the agents did on a job, by its name: each stretch of a session the job was current in, oldest first.
    A job is current from its prompt to the next prompt of another job (prompts without a job, an answer or a
    message, stay in it), and a session taken up again after a restart (`why` resume) carries on the job it was on.
    Each stretch has its session's fields (as `all_sessions` gives them, `worker` included), its own `from` and `to`
    (local times; `to` None: to the session's end) and its `events`, the log's, for `client.steps` or `fold`."""
    out: list[dict] = []
    on: dict[str, str | None] = {}  # the job each session id was last on, carried into the session that resumes it
    for s in of_job(logs, job):
        cur = on.get(s["session"]) if s["why"] == "resume" else None
        start = 0 if cur == job else None
        frm = s["at"] if cur == job else None
        events = read(logs, s["worker"], s)
        for i, e in enumerate(events):
            if e.get("kind") != "prompt" or not isinstance(e.get("job"), dict):
                continue
            name = e["job"].get("name")
            if name == job and start is None:
                start, frm = i, local(e["at"])
            elif name != job and start is not None:
                out.append(_stretch(s, frm, local(e["at"]), events[start:i]))
                start = None
            cur = name
        if start is not None:
            out.append(_stretch(s, frm, None, events[start:]))
        if s["session"]:
            on[s["session"]] = cur
    return out


def resumable(logs: Path, job: str, worker: str, agents: dict[str, dict]) -> dict | None:
    """The job's latest session, when the worker can take it up again: the same folder and agent, and no agent's
    session now (its own included, where taking it up changes nothing). Agents as the supervisor's status gives them."""
    w = agents.get(worker) or {}
    live = {a.get("session") for a in agents.values()}
    worked = [s for s in of_job(logs, job) if any(j.get("name") == job for j in s["jobs"])]
    s = worked[-1] if worked else None
    if not s or s["session"] in live or s.get("cwd") != w.get("cwd") or s.get("agent") != w.get("agent"):
        return None
    return s


def unwrapped(output: str) -> str:
    """An MCP result logged as JSON, before the supervisor kept its text alone: its text blocks."""
    if not output.startswith('[{"type": "text"'):
        return output
    try:
        return "\n".join(c.get("text", "") for c in json.loads(output))
    except (json.JSONDecodeError, AttributeError):
        return output


def _step(e: dict, at: str, calls: dict) -> dict | None:
    """One supervisor event as a step of its turn; a tool's end fills in the step its start made."""
    k = e["kind"]
    if k in ("message", "thought") and e.get("text", "").strip():
        return {"kind": "say" if k == "message" else "thought", "text": e["text"].strip(), "at": at}
    if k == "plan":
        return {"kind": "plan", "text": "", "at": at, "entries": e.get("entries") or []}
    if k == "tool":
        calls[e["id"]] = {"kind": "tool", "id": e["id"], "at": at, "text": "", "name": e.get("name") or e.get("tool") or "tool",
                          "title": e.get("title") or "", "input": e.get("input"), "status": "running"}
        return calls[e["id"]]
    if k == "tool_done" and e.get("id") in calls:
        calls[e["id"]].update(status=e.get("status"), output=unwrapped(e.get("output") or ""), diffs=e.get("diffs") or [],
                              title=e.get("title") or calls[e["id"]]["title"])
    elif k == "permission":
        return {"kind": "sys", "text": f"asks permission: {e.get('tool') or ''}".strip(": "), "at": at}
    elif k in ("crashed", "failed", "interrupted", "resumed", "cancel"):
        return {"kind": "sys", "text": k, "at": at}
    return None


def fold(log: list[dict]) -> tuple[list[dict], list[dict]]:
    """A session's events as its turns (the brief a job's turn was sent, the steps it took, the words it ended on)
    and what befell the agent between turns."""
    turns: list[dict] = []
    loose: list[dict] = []
    cur: dict | None = None
    calls: dict[str, dict] = {}
    for e in log:
        at = datetime.datetime.fromisoformat(e["at"]).astimezone().strftime(ISO)
        if e["kind"] == "prompt":
            _, _, brief = e.get("text", "").partition("\n\n---\n\n")
            cur, calls = {"type": "turn", "at": at, "end": None, "stop": None, "brief": brief, "steps": [], "final": "", "after": []}, {}
            turns.append(cur)
        elif cur is not None:
            step = _step(e, at[11:], calls)  # a step shows its time of day; the turn keeps the date
            if step and cur["end"] and step["kind"] == "sys":  # a crash or a resume after the turn ended stands on its own
                loose.append({"type": "sys", "at": at, "text": step["text"]})
            elif step:
                cur["steps"].append(step)
            if e["kind"] == "turn":
                cur["end"], cur["stop"] = at, e.get("stop")
                if cur["steps"] and cur["steps"][-1]["kind"] == "say":
                    cur["final"] = cur["steps"].pop()["text"]
    return turns, loose


BEGAN = {"resume": "took up an earlier session again", "lost": "its session could not be resumed, so it began a new one"}
_folded: dict[tuple, tuple] = {}  # a closed session's turns, by its log and span: it no longer changes


def _fold_of(logs: Path, name: str, s: dict) -> tuple[list[dict], list[dict]]:
    key = (str(logs), name, s["start"], s["end"])
    got = _folded.get(key) if s["end"] is not None else None
    if got is None:
        got = fold(read(logs, name, s))
        if s["end"] is not None:
            if len(_folded) > 64:
                _folded.clear()
            _folded[key] = got
    return json.loads(json.dumps(got))  # a copy: the caller's turns get the board's events


def blocks(logs: Path, name: str, s: dict, events: list[dict], job_of=lambda ev: None, during: frozenset = frozenset(),
           hidden: frozenset = frozenset(), keep: int = 0) -> list[dict]:
    """One session of a worker's as a board draws it, in time: each job given it (`job`), each turn (`fold`'s), what
    befell it (`sys`), and the board's own events by the worker (`event`, the event as `ev`). An event while a turn
    ran goes into the turn's `after`, so it reads among the turn's steps; what you sent at a turn's first second
    started it, and stands before it, unless its action is in `during` (a note, a question: the turn's own).

    `events` are the board's, oldest first, each with `at` (local time, as the turns have it) and `action`; from a
    minute before the session began, so the job it began with is among them. `job_of(ev)` says which give a job (its
    `kind`, `name` and whatever else the divider shows), else None; actions in `hidden` are not shown. With keep, only
    the latest turns."""
    turns, loose = _fold_of(logs, name, s)
    if keep:
        turns = turns[-keep:]
    since = max(turns[0]["at"] if keep and len(turns) == keep else "", s.get("at") or "")
    if s.get("why") in BEGAN and s.get("at"):
        loose.insert(0, {"type": "sys", "at": s["at"], "text": BEGAN[s["why"]]})
    lead = (datetime.datetime.fromisoformat(s["at"]) - datetime.timedelta(seconds=60)).strftime(ISO) if s.get("at") else ""
    sent = [j.get("name") for j in s.get("jobs") or []]
    out: list[dict] = []
    for ev in events:
        if ev.get("action") in hidden:
            continue
        job = job_of(ev)
        if job:
            begun = sent and job.get("name") == sent[0] and lead <= ev["at"] < since  # the job the session began for
            if (ev["at"] >= since or begun) and (not sent or job.get("name") in sent):
                out.append({"type": "job", "at": ev["at"], **job})
            continue
        if ev["at"] < since:
            continue
        within = next((t for t in reversed(turns) if (t["at"] <= ev["at"] if ev.get("action") in during else t["at"] < ev["at"])
                       and ev["at"] <= (t["end"] or "9")), None)
        if within:
            within["after"].append(ev)
        else:
            out.append({"type": "event", "at": ev["at"], "ev": ev})
    rank = {"job": 0, "event": 1, "turn": 2, "sys": 3}  # at the same second: the job, what you sent, the turn it started
    return sorted(out + turns + [x for x in loose if x["at"] >= since], key=lambda b: (b["at"], rank[b["type"]]))


def tokens(e: dict) -> dict[str, list[int]]:
    """A turn's tokens by model, each [input, cache writes, cache reads, output]. Any ACP agent reports the turn's
    `usage`; Claude's and Codex's adapters also split it by model, Claude's the models it runs in the background included."""
    if e.get("models"):
        def n(c: dict) -> list[int]:  # Codex's adapter names cache writes cacheWriteInputTokens
            return [c.get("inputTokens", 0), c.get("cachedWriteTokens", c.get("cacheWriteInputTokens", 0)),
                    c.get("cachedInputTokens", 0), c.get("outputTokens", 0)]
        return {m["model"]: n(m.get("token_count") or {}) for m in e["models"]}
    u = e.get("usage") or {}
    counts = [u.get(k, 0) for k in ("inputTokens", "cachedWriteTokens", "cachedReadTokens", "outputTokens")]
    return {"?": counts} if any(counts) else {}


def turns_since(logs: Path, read: dict) -> tuple[list[dict], dict]:
    """The turns ended since the last read, oldest first per log: each its agent, when it began and ended (local),
    its stop reason, cost and tokens by model. `read` is what the last call returned, `{}` the first time; the app
    keeps it with the turns, in one transaction."""
    read, out = dict(read), []
    for log in sorted(logs.glob("*.jsonl")) if logs.exists() else []:
        mark = dict(read.get(log.name) or {"offset": 0, "began": None})
        size = log.stat().st_size
        if size < mark["offset"]:  # a log made again for a new agent of the same name
            mark = {"offset": 0, "began": None}
        if size == mark["offset"]:
            continue
        with log.open("rb") as f:
            f.seek(mark["offset"])
            data = f.read()
        end = data.rfind(b"\n") + 1  # a line still being written waits for the next read
        for line in data[:end].splitlines():
            if b'"prompt"' not in line and b'"turn"' not in line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("kind") == "prompt":
                mark["began"] = local(e["at"])
            elif e.get("kind") == "turn" and (models := tokens(e)):
                at = local(e["at"])
                out.append({"agent": log.stem, "began": mark["began"] or at, "at": at, "stop": e.get("stop"),
                            "cost": e.get("cost"), "models": models})
                mark["began"] = None
        read[log.name] = {**mark, "offset": mark["offset"] + end}
    return out, read
