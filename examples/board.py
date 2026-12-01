"""A board in one terminal: the smallest app on acppool. Workers join, take work, ask and get answers, while each
one's steps print as they happen. Every decision about a job is acppool's default (`push.App`): a job is one turn,
its brief is its text.

    python3 examples/board.py

    join <kind> <folder> [name]  a worker running claude, grok or fake, in that folder
    give <worker> <text>     a job; queued when the worker is busy
    answer <worker> <question-number> <text>   the answer to its question
    allow <worker> <option>  the answer to a permission it asks
    say <worker> <text>      a message, steered into its turn when it runs
    who                      the workers and what each does
"""

import subprocess
import sys
import threading
import time
from pathlib import Path

from agentd import DB, STATE

from acppool import client, control, needs, pool, push


class Supervisor:
    """push.Supervisor: commands over the socket, the agents from the file it keeps."""

    def call(self, op: str, **args) -> dict:
        return client.call(STATE / "agentd.sock", op, **args)

    def agents(self) -> dict[str, dict]:
        return client.agents(STATE / "agents.json")


STORE, SUP = pool.SqliteStore(DB), Supervisor()
APP = push.App(STORE, SUP)
OUT = threading.Lock()
QUESTIONS: dict[str, tuple[int, str]] = {}  # the question number printed in this terminal and its durable ID


def show(line: str) -> None:
    with OUT:
        print(f"\r\033[K{line}\n> ", end="", flush=True)


def start_supervisor() -> None:
    try:
        SUP.call("status", timeout=2)
    except (OSError, RuntimeError):
        STATE.mkdir(exist_ok=True)
        log = open(STATE / "agentd.log", "a")
        subprocess.Popen([sys.executable, str(Path(__file__).with_name("agentd.py"))], stdout=log, stderr=log,
                         start_new_session=True)  # its own session: it outlives the board
        for _ in range(100):
            time.sleep(0.1)
            try:
                SUP.call("status", timeout=2)
                return
            except (OSError, RuntimeError):
                pass


def watch() -> None:
    """Each worker's new steps, and what waits on the human, printed once; a board started again shows each
    worker's last few steps first, its turns having gone on without it."""
    offsets, seen = {}, set()
    while True:
        for name in STORE.read():
            new = name not in offsets
            events, offsets[name] = client.events(STATE / "sessions", name, offsets.get(name, 0))
            for s in client.steps(events)[-3 if new else 0:]:
                if s["kind"] == "human" or s["kind"] == "result" and s["text"][:1] in "[{":  # its own prompts; raw data
                    continue
                mark = {"tool": ">", "result": "<", "error": "!"}.get(s["kind"], "·")
                show(f"{name} {mark} {s['text'][:110] if mark in '<!' else s['text']}")
            if not new and any(e["kind"] == "turn" for e in events):
                show(f"{name} ends its turn")
        for n in needs.fresh(needs.needs(pool.workers(STORE, SUP.agents()), lambda n: ""), seen):
            seen.add(n["key"])
            if n["kind"] != "turn":
                opts = "  [" + " | ".join(f"{i}) {label}" for i, label in n["options"]) + "]" if n["options"] else ""
                if n["kind"] == "ask":
                    q = n["worker"]["question"]
                    name = n["worker"]["name"]
                    number = QUESTIONS.get(name, (0, ""))[0] + 1
                    QUESTIONS[name] = number, q.get("id") or q["at"]
                    opts += f"  (answer {name} {number} <text>)"
                show(f"{n['worker']['name']} {'asks' if n['kind'] == 'ask' else 'wants'}: {n['text']}{opts}")
        time.sleep(0.3)


def command(line: str) -> None:
    verb, _, rest = line.partition(" ")
    name, _, text = rest.partition(" ")
    if verb == "join":
        folder, _, wanted = text.partition(" ")
        cwd = str(Path(folder).expanduser().resolve())
        w = pool.join(STORE, set(SUP.agents()), cwd, name, *([[wanted]] if wanted else []))
        SUP.call("start", name=w, agent=name, cwd=cwd)
        show(f"{w} joined, running {name}")
    elif verb == "give":
        place = control.give(APP, name, {"kind": "job", "name": text})
        show(f"{name} {'took it' if not place else f'queued it, {place} in line'}")
    elif verb == "answer":
        selected, _, reply = text.partition(" ")
        number, question_id = QUESTIONS.get(name, (0, ""))
        if selected != str(number) or not question_id:
            raise ValueError("use the number printed beside the current question")
        control.answer(APP, name, reply, question_id)
    elif verb in ("allow", "say"):
        {"allow": control.permit, "say": control.say}[verb](APP, name, text)
    elif verb == "who":
        for w in pool.workers(STORE, SUP.agents()):
            show(f"{w['name']}: {w['status']}" + (f", on {w['job']['name'][:50]}" if w["job"] else ""))
    elif verb:
        show(__doc__.split("\n\n")[2])


if __name__ == "__main__":
    start_supervisor()
    threading.Thread(target=push.run, args=(lambda: APP, 1.0), daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
    show("acppool board: join, give, answer, allow, say, who; Ctrl-D to leave (the workers stay)")
    try:
        while True:
            line = input().strip()
            try:
                command(line)
            except ValueError as e:
                show(f"no: {e}")
    except (EOFError, KeyboardInterrupt):
        print()
