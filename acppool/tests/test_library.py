"""acppool's parts on their own, with no agent running: the store, the push, the controls, the needs, the MCP tools."""

import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path


class Library(unittest.TestCase):
    """The library on its own: a memory or SQLite store, a fake supervisor, the simplest app."""

    def test_it_imports_only_the_standard_library_and_itself(self):
        import ast
        for f in sorted(Path(__file__).resolve().parent.parent.glob("*.py")):
            for node in ast.walk(ast.parse(f.read_text())):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else []
                for n in names:
                    top = n.split(".")[0]
                    self.assertTrue(top == "acppool" or top in sys.stdlib_module_names, f"{f.name} imports {n}")

    def test_its_annotations_hold_on_every_python_it_supports(self):
        """Python 3.14 reads an annotation only when asked; before it, one that fails keeps its module from importing."""
        import importlib
        import inspect
        for f in sorted(Path(__file__).resolve().parent.parent.glob("*.py")):
            module = importlib.import_module(f"acppool.{f.stem}")
            owners = [module] + [c for c in vars(module).values() if inspect.isclass(c) and c.__module__ == module.__name__]
            for owner in owners:
                for name, x in vars(owner).items():
                    if inspect.isfunction(getattr(x, "__func__", x)):
                        getattr(x, "__func__", x).__annotations__  # raises where an annotation cannot be read

    def test_its_mcp_server_asks_and_waits_for_the_agent_it_serves(self):
        import io
        import os
        from unittest import mock
        from acppool import mcp, pool as lib
        store = lib.MemoryStore()
        lib.join(store, set(), "/x", "claude", ["w"])
        seen = []
        tools = [mcp.Tool("echo", "says it back", {"type": "object"}, lambda me, a: print(me) or a["text"])]
        tools += mcp.pool_tools(store, on_ask=lambda me, q: seen.append((me, q["text"])))
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
        calls = [("echo", {"text": "hi"}), ("echo", {}), ("ask", {"question": "which?", "options": ["a", "b"], "recommend": "b"}),
                 ("ask", {"question": "", "options": ["a"], "recommend": "C"}), ("wait", {"pid": os.getpid(), "what": "a run"}),
                 ("wait", {"pid": "x", "what": "no"}), ("nope", {})]
        msgs += [{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": n, "arguments": a}} for i, (n, a) in enumerate(calls, 2)]
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"ACPPOOL_AGENT": "w"}):
            mcp.serve(tools, "pool", stdin=io.StringIO("".join(json.dumps(m) + "\n" for m in msgs)), stdout=out)
        got = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual(got[0]["result"]["serverInfo"]["name"], "pool")
        self.assertEqual([t["name"] for t in got[1]["result"]["tools"]], ["echo", "ask", "wait"])
        res = [(not r["result"]["isError"], r["result"]["content"][0]["text"]) for r in got[2:]]
        self.assertEqual([ok for ok, _ in res], [True, False, True, False, True, False, False])
        self.assertEqual(res[0][1], "w\nhi")  # what a tool prints joins its answer, never the protocol's stdout
        self.assertIn("missing the argument", res[1][1])
        w = store.read()["w"]
        self.assertEqual((w["question"]["text"], w["question"]["recommend"]), ("which?", "B"))
        self.assertEqual(seen, [("w", "which?")])
        self.assertEqual((w["waiting"]["pid"], w["waiting"]["what"]), (os.getpid(), "a run"))

    def test_sessions_index_a_log_by_opaque_jobs_and_find_one_to_resume(self):
        from acppool import sessions
        logs = Path(tempfile.mkdtemp(prefix="acppool-"))
        self.addCleanup(shutil.rmtree, logs, True)
        f = logs / "w.jsonl"
        lines = [{"kind": "session", "session": "s1", "why": "start", "cwd": "/a", "agent": "x"},
                 {"kind": "prompt", "text": "go", "job": {"kind": "anything", "name": "j1"}},
                 {"kind": "turn", "stop": "end_turn"},
                 {"kind": "session", "session": "s2", "why": "run", "cwd": "/a", "agent": "x", "previous": "s1"}]
        f.write_text("".join(json.dumps({"at": f"2026-11-27T10:00:0{i}+00:00", **e}) + "\n" for i, e in enumerate(lines)))
        got = sessions.sessions(logs, "w")
        self.assertEqual([(x["session"], x["why"], [j["name"] for j in x["jobs"]]) for x in got], [("s1", "start", ["j1"]), ("s2", "run", [])])
        self.assertTrue((logs / ".index" / "w.json").exists())
        self.assertEqual([e["kind"] for e in sessions.read(logs, "w", got[0])], ["session", "prompt", "turn"])
        live = {"w": {"session": "s2", "cwd": "/a", "agent": "x"}}
        self.assertEqual(sessions.resumable(logs, "j1", "w", live)["session"], "s1")
        self.assertIsNone(sessions.resumable(logs, "j1", "w", {**live, "v": {"session": "s1"}}))  # another agent's now
        self.assertIsNone(sessions.resumable(logs, "j1", "w", {"w": {**live["w"], "cwd": "/b"}}))  # another folder
        f.unlink()
        f.write_text(json.dumps({"at": "2026-11-27T11:00:00+00:00", "kind": "session", "session": "s9", "why": "start"}) + "\n")
        self.assertEqual([x["session"] for x in sessions.sessions(logs, "w")], ["s9"])  # a log made again starts afresh

    def test_a_jobs_stretches_follow_its_prompts_across_jobs_workers_and_restarts(self):
        from acppool import sessions
        logs = Path(tempfile.mkdtemp(prefix="acppool-"))
        self.addCleanup(shutil.rmtree, logs, True)

        def log(name: str, lines: list[dict], hour: int) -> None:
            (logs / f"{name}.jsonl").write_text("".join(json.dumps({"at": f"2026-11-27T{hour}:00:{i:02d}+00:00", **e}) + "\n"
                                                        for i, e in enumerate(lines)))

        def job(name: str) -> dict:
            return {"kind": "prompt", "text": name, "job": {"name": name}}

        say = [{"kind": "message", "text": t} for t in ("a", "b", "c", "d", "e", "f")]
        log("w", [{"kind": "session", "session": "s1", "why": "start"}, job("j0"), say[0], job("j1"), say[1],
                  {"kind": "prompt", "text": "an answer"}, say[2], job("j2"), say[3], job("j1"), say[4],
                  {"kind": "session", "session": "s1", "why": "resume"}, say[5],
                  {"kind": "session", "session": "s3", "why": "start"}, job("j9")], 10)
        log("v", [{"kind": "session", "session": "s5", "why": "start"}, job("j1"), say[0], job("j2"),
                  {"kind": "session", "session": "s5", "why": "resume"}, say[1]], 11)
        got = sessions.job_stretches(logs, "j1")
        texts = [(g["worker"], g["session"], g["why"], [e.get("text") for e in g["events"]]) for g in got]
        self.assertEqual(texts, [("w", "s1", "start", ["j1", "b", "an answer", "c"]),
                                 ("w", "s1", "start", ["j1", "e"]),
                                 ("w", "s1", "resume", [None, "f"]),  # it was on j1 when the supervisor restarted
                                 ("v", "s5", "start", ["j1", "a"])])  # v was on j2 by its restart: not j1's
        self.assertEqual([(g["from"], g["to"]) for g in got],
                         [(sessions.local("2026-11-27T10:00:03+00:00"), sessions.local("2026-11-27T10:00:07+00:00")),
                          (sessions.local("2026-11-27T10:00:09+00:00"), None),
                          (sessions.local("2026-11-27T10:00:11+00:00"), None),
                          (sessions.local("2026-11-27T11:00:01+00:00"), sessions.local("2026-11-27T11:00:03+00:00"))])
        self.assertEqual(sessions.job_stretches(logs, "nothing"), [])

    def test_a_session_reads_as_blocks_with_the_boards_events_in_time(self):
        from acppool import sessions
        logs = Path(tempfile.mkdtemp(prefix="acppool-"))
        self.addCleanup(shutil.rmtree, logs, True)
        at = lambda m, sec: f"2026-11-27T10:{m:02d}:{sec:02d}+00:00"
        lines = [(at(1, 0), {"kind": "session", "session": "s1", "why": "resume"}),
                 (at(1, 0), {"kind": "prompt", "text": "fix it", "job": {"name": "j1"}}),
                 (at(1, 5), {"kind": "message", "text": "on it"}),
                 (at(1, 30), {"kind": "turn", "stop": "end_turn"}),
                 (at(2, 0), {"kind": "prompt", "text": "and this"}),
                 (at(2, 9), {"kind": "turn", "stop": "end_turn"})]
        (logs / "w.jsonl").write_text("".join(json.dumps({"at": t, **e}) + "\n" for t, e in lines))
        s = sessions.sessions(logs, "w")[0]
        local = lambda m, sec: sessions.local(at(m, sec))
        board = [{"at": local(0, 30), "action": "assign", "kind": "issue", "name": "j1"},  # given just before the session
                 {"at": local(1, 0), "action": "note", "text": "noted at its first second"},
                 {"at": local(1, 10), "action": "message", "text": "while it ran"},
                 {"at": local(1, 40), "action": "take", "text": "hidden"},
                 {"at": local(2, 0), "action": "message", "text": "and this"}]
        job = lambda ev: {"kind": ev["kind"], "name": ev["name"]} if ev["action"] == "assign" else None
        got = sessions.blocks(logs, "w", s, board, job_of=job, during=frozenset({"note"}), hidden=frozenset({"take"}))
        self.assertEqual([b["type"] for b in got], ["job", "turn", "sys", "event", "turn"])  # at one second: the turn, then what befell it
        self.assertEqual(got[0]["name"], "j1")
        self.assertEqual(got[2]["text"], sessions.BEGAN["resume"])
        self.assertEqual([e["text"] for e in got[1]["after"]], ["noted at its first second", "while it ran"])
        self.assertEqual(got[3]["ev"]["text"], "and this")  # it started the second turn: before it
        self.assertEqual([b["type"] for b in sessions.blocks(logs, "w", s, board, keep=1)], ["event", "turn"])  # the latest turn, with what started it

    def test_the_push_runs_on_any_store_and_the_simplest_app(self):
        from acppool import pool, push

        class Supervisor:
            def __init__(self):
                self.sent, self.state = [], {"w": {"state": "idle"}}

            def call(self, op, **args):
                self.sent.append((op, args))
                return {}

            def agents(self):
                return self.state

        sup, store = Supervisor(), pool.MemoryStore()
        app = push.App(store, sup)
        w = pool.join(store, set(), "/x", names=["w"])
        pool.queue(store, w, "job", "a", note="first")
        pool.queue(store, w, "job", "b")
        self.assertEqual(push.advance(app, w), "job")
        self.assertTrue(sup.sent[-1][1].pop("dispatch"))
        self.assertEqual(sup.sent[-1], ("prompt", {"name": "w", "text": "a", "job": {"kind": "job", "name": "a", "run": "a"}}))
        self.assertEqual(store.read()[w]["job"]["note"], "first")  # the app's own fields, carried as given
        self.assertEqual(push.advance(app, w), "job")  # one turn, its own run: the next job in a fresh session
        self.assertEqual([op for op, _ in sup.sent], ["prompt", "reset", "prompt"])
        self.assertEqual(store.read()[w]["run"], "b")
        pool.message(store, w, "hi")
        self.assertEqual(push.advance(app, w), "messages")
        self.assertEqual(store.read()[w]["inbox"], [])
        self.assertEqual(sup.sent[-1][1]["text"], "Message from the pool: hi")
        # the push's loop, on its own thread: what is queued goes out without anyone calling advance
        import threading
        pool.queue(store, w, "job", "c")
        stop, errors = threading.Event(), []
        t = threading.Thread(target=push.run, args=(lambda: app, 0.01, stop, errors.append))
        t.start()
        self.addCleanup(stop.set)
        for _ in range(200):
            if store.read()[w]["run"] == "c":
                break
            time.sleep(0.01)
        stop.set()
        t.join(1)
        self.assertEqual((store.read()[w]["run"], errors, t.is_alive()), ("c", [], False))

    def test_a_turn_cut_off_is_carried_on_only_where_the_app_says_how(self):
        from acppool import pool, push

        class Supervisor:
            def __init__(self):
                self.sent = []

            def call(self, op, **args):
                self.sent.append((op, args))
                return {}

            def agents(self):
                return {"w": {"state": "idle", "turn": {"began": "t", "stop": "interrupted"}}}

        sup, store = Supervisor(), pool.MemoryStore()
        app = push.App(store, sup)
        w = pool.join(store, set(), "/x", names=["w"])
        pool.assign(store, w, "job", "a", "do a")
        with store.changing() as p:
            p[w]["job"]["taken"], p[w]["run"] = pool.now(), "a"
        self.assertEqual(push.advance(app, w), "")  # by default it waits for the human
        self.assertEqual(pool.status(store.read()[w], sup.agents()[w]), "stopped")
        app.interrupted = lambda job, worker: f"Carry on with {job['name']}, {worker}."
        self.assertEqual(push.advance(app, w), "resume")
        self.assertEqual(sup.sent[-1], ("prompt", {"name": "w", "text": "Carry on with a, w.", "job": {"kind": "job", "name": "a", "run": "a"}}))

    def test_what_waits_on_the_human_has_a_key_each_new_ask_changes(self):
        from acppool.needs import fresh, needs
        q = {"text": "Which? (A) one (B) two. I recommend B", "at": "t1", "answer": None, "options": []}
        members = [{"name": "a", "status": "asking", "question": q, "live": {}},
                   {"name": "b", "status": "approve", "question": None, "live": {"since": "s", "permission": {"tool": "Bash", "options": [{"id": "y", "name": "Allow"}]}}},
                   {"name": "c", "status": "replied", "question": None, "live": {"turn": {"began": "b1"}}},
                   {"name": "d", "status": "working", "question": None, "live": {}}]
        got = needs(members, lambda n: f"{n} said")
        self.assertEqual([(x["kind"], x["key"]) for x in got], [("ask", "a|ask|t1"), ("permit", "b|permit|s"), ("turn", "c|turn|b1")])
        self.assertEqual((got[0]["options"], got[0]["recommend"]), ([("A", "one"), ("B", "two.")], "B"))
        self.assertEqual((got[1]["options"], got[2]["text"]), ([("y", "Allow")], "c said"))
        self.assertEqual([x["key"] for x in fresh(got, {"a|ask|t1"})], ["b|permit|s", "c|turn|b1"])

    def test_the_controls_give_clear_reset_and_end_on_the_simplest_app(self):
        from acppool import control, pool, push

        class Supervisor:
            def __init__(self):
                self.sent = []

            def call(self, op, **args):
                self.sent.append(op)
                self.text = args.get("text", "")
                if "before_reset" in args:
                    args["before_reset"]()
                return {}

            def agents(self):
                return {"w": {"state": "idle"}}

        sup, store = Supervisor(), pool.MemoryStore()
        app = push.App(store, sup)
        w = pool.join(store, set(), "/x", names=["w"])
        app.job_over = lambda job, worker: bool(job.get("ended"))  # a job the human ends
        self.assertEqual(control.give(app, w, {"kind": "talk", "name": "t"}), 0)
        self.assertEqual(control.give(app, w, {"kind": "job", "name": "j"}), 1)
        self.assertEqual(sup.sent, ["prompt"])
        control.clear(app, w)
        self.assertEqual(sup.sent, ["prompt", "reset"])  # as /clear: nothing sent
        self.assertTrue(store.read()[w]["job"]["await"])
        self.assertEqual(store.read()[w]["job"]["brief"], "t")  # its brief stays its own
        control.say(app, w, "go on")
        self.assertEqual(sup.sent[-1], "prompt")  # the held job, with what the human said
        self.assertEqual(sup.text.count("Your context was cleared"), 1)
        control.clear(app, w)
        control.say(app, w, "once more")
        self.assertEqual(sup.text.count("Your context was cleared"), 1)  # said once each time it is cleared
        self.assertNotIn("cleared", store.read()[w]["job"])
        self.assertEqual(control.end(app, w), "w: t ended")
        self.assertEqual(store.read()[w]["job"]["name"], "j")  # the next, given at the end of the turn
        self.assertEqual(control.reset(app, w), "w: reset, j back to the pool")
        self.assertEqual((store.read()[w]["job"], store.read()[w]["queue"]), (None, []))
        with self.assertRaisesRegex(ValueError, "holds no job"):
            control.takeback(app, w)

    def test_drop_move_interrupt_and_remove_keep_the_pool_whole(self):
        from acppool import control, pool, push

        class Supervisor:
            def __init__(self):
                self.sent, self.state, self.gone = [], {"w": "busy", "v": "idle"}, False

            def call(self, op, **args):
                if op == "stop" and self.gone:
                    del self.state[args["name"]]
                    raise RuntimeError("no agent")
                self.sent.append((op, args.get("name"), args.get("text", "")))
                return {}

            def agents(self):
                return {n: {"state": st} for n, st in self.state.items()}

        sup, store = Supervisor(), pool.MemoryStore()
        app = push.App(store, sup)
        given = []
        app.give_back = lambda worker, job: given.append(job["name"])
        w, v = (pool.join(store, set(), "/x", names=[n]) for n in ("w", "v"))
        pool.assign(store, w, "job", "j", "do j")
        with store.changing() as p:
            p[w]["job"]["taken"] = "now"
        pool.ask(store, w, "which way?")
        pool.queue(store, w, "job", "k")
        self.assertEqual(control.drop(app, w), "j: dropped from w")
        m = store.read()[w]
        self.assertEqual((m["job"], m["question"], given), (None, None, ["j"]))
        self.assertEqual(sup.sent[-1], ("steer", "w", "Message from the pool: Your job j was dropped. Stop that work and end your turn."))
        with self.assertRaisesRegex(ValueError, "holds no job"):
            control.drop(app, w)

        with self.assertRaisesRegex(ValueError, "no worker x to move it to"):
            control.move(app, w, "k", "x")
        self.assertEqual([q["name"] for q in store.read()[w]["queue"]], ["k"])  # still where it was
        self.assertEqual(control.move(app, w, "k", v), f"k: moved from {w} to {v}")
        self.assertEqual(store.read()[v]["job"]["name"], "k")

        sent = len(sup.sent)
        control.interrupt(app, v)  # idle: nothing to cancel, held all the same
        self.assertTrue(store.read()[v]["held"])
        self.assertNotIn("cancel", [op for op, *_ in sup.sent[sent:]])

        sup.gone = True
        control.remove(app, v)  # its agent went meanwhile
        self.assertNotIn(v, store.read())

    def test_delivery_acknowledges_only_messages_in_the_prompt(self):
        from unittest.mock import Mock
        from acppool import pool, push

        for with_job in (False, True):
            with self.subTest(with_job=with_job):
                store, sup = pool.MemoryStore(), Mock()
                w = pool.join(store, set(), "/x", names=["w"])
                sup.agents.return_value = {w: {"state": "idle"}}
                if with_job:
                    pool.assign(store, w, "job", "task", "brief", **{"await": True})
                # An inbox persisted by an older board, including two identical entries.
                pool.mark(store, w, "inbox", [{"text": "same", "at": "old"} for _ in range(2)])
                app = push.App(store, sup)
                sup.call.side_effect = RuntimeError("busy")
                self.assertEqual(push.advance(app, w), "")
                ids = {m["id"] for m in store.read()[w]["inbox"]}
                self.assertEqual(len(ids), 2)
                sup.call.side_effect = lambda *args, **kwargs: pool.message(store, w, "same")
                self.assertEqual(push.advance(app, w), "job" if with_job else "messages")
                self.assertEqual(sup.call.call_args.kwargs["text"].count("same"), 2)
                remaining = store.read()[w]["inbox"]
                self.assertEqual(len(remaining), 1)
                self.assertNotIn(remaining[0]["id"], ids)

    def test_move_rolls_back_and_preserves_custom_fields(self):
        from unittest.mock import Mock
        from acppool import control, pool, push

        store, sup = pool.MemoryStore(), Mock()
        app = push.App(store, sup)
        for name in ("a", "b"):
            pool.join(store, set(), "/x", names=[name])
            pool.queue(store, name, "task", "same", project={"number": 7})
        sup.agents.return_value = {n: {"state": "idle"} for n in ("a", "b")}
        before = store.read()
        with self.assertRaisesRegex(ValueError, "already has"):
            control.move(app, "a", "same", "b")
        self.assertEqual(store.read(), before)
        pool.unqueue(store, "b", "same")
        pool.hold(store, "b", True)
        control.move(app, "a", "same", "b")
        self.assertEqual(store.read()["b"]["queue"][0]["project"], {"number": 7})
        control.hold(app, "b", False)
        self.assertEqual(store.read()["b"]["job"]["project"], {"number": 7})

    def test_queue_changes_during_brief_preparation_are_preserved(self):
        from unittest.mock import Mock
        from acppool import pool, push

        store, sup = pool.MemoryStore(), Mock()
        w = pool.join(store, set(), "/x", names=["w"])
        sup.agents.return_value = {w: {"state": "idle"}}
        app = push.App(store, sup)
        pool.queue(store, w, "task", "a")
        def requeue(item, worker):
            pool.queue(store, worker, "task", "b", first=True)
            return item["name"]
        app.brief = requeue
        self.assertEqual(push.advance(app, w), "")
        self.assertEqual([q["name"] for q in store.read()[w]["queue"]], ["b", "a"])
        self.assertIsNone(store.read()[w]["job"])

    def test_a_failing_brief_keeps_the_item_and_other_workers_advance(self):
        from unittest.mock import Mock
        from acppool import pool, push

        store, sup = pool.MemoryStore(), Mock()
        for name in ("a", "b"):
            pool.join(store, set(), "/x", names=[name])
            pool.queue(store, name, "task", name)
        sup.agents.return_value = {n: {"state": "idle"} for n in ("a", "b")}
        app = push.App(store, sup)
        def brief(item, worker):
            if worker == "a":
                raise ValueError("missing brief")
            return item["name"]
        app.brief = brief
        stop, errors = Mock(), []
        stop.wait.side_effect = [False, True]
        push.run(lambda: app, stop=stop, on_error=errors.append)
        self.assertEqual([str(e) for e in errors], ["worker a: missing brief"])
        self.assertEqual(store.read()["a"]["queue"][0]["name"], "a")
        self.assertIsNone(store.read()["a"]["job"])
        self.assertTrue(store.read()["b"]["job"]["taken"])
        app.brief = lambda item, worker: "recovered"
        self.assertEqual(push.advance(app, "a"), "job")

    def test_join_skips_occupied_suffixes_after_a_worker_leaves(self):
        from acppool import pool
        store = pool.MemoryStore()
        def join(taken=()):
            return pool.join(store, set(taken), "/tmp", names=["ada"])
        join()
        removed, existing = join(), join()
        pool.assign(store, existing, "task", "keep", "do this")
        pool.leave(store, removed)
        self.assertEqual(join(["ada-5"]), "ada-6")
        self.assertEqual(store.read()[existing]["job"]["name"], "keep")

    def test_retry_keeps_the_prepared_job_and_explicit_queued_brief(self):
        from unittest.mock import Mock
        from acppool import control, pool, push
        store, sup = pool.MemoryStore(), Mock()
        w = pool.join(store, set(), "/tmp", names=["w"])
        app = push.App(store, sup)
        sup.agents.return_value = {w: {"state": "busy"}}
        control.give(app, w, {"kind": "task", "name": "42", "brief": "custom instructions"})
        sup.agents.return_value = {w: {"state": "idle"}}
        app.marks = Mock(side_effect=ValueError("cannot prepare marks"))
        with self.assertRaisesRegex(ValueError, "cannot prepare"):
            push.advance(app, w)
        sup.call.assert_not_called()
        app.marks.side_effect = None
        app.marks.return_value = {"label": "saved"}
        sup.call.side_effect = [RuntimeError("lost acknowledgment"), {}]
        self.assertEqual(push.advance(app, w), "")
        self.assertEqual(push.advance(push.App(store, sup), w), "job")
        first, retry = sup.call.call_args_list
        self.assertEqual(first, retry)
        self.assertEqual(first.kwargs["text"], "custom instructions")
        self.assertTrue(first.kwargs["dispatch"])
        self.assertEqual(store.read()[w]["label"], "saved")

    def test_errored_turn_keeps_job_until_explicit_end(self):
        from unittest.mock import Mock
        from acppool import control, pool, push
        store, sup = pool.MemoryStore(), Mock()
        app = push.App(store, sup)
        w = pool.join(store, set(), "/tmp", names=["w"])
        pool.assign(store, w, "work", "first", "first", taken="now")
        pool.queue(store, w, "work", "next")
        sup.agents.return_value = {w: {"state": "idle", "turn": {"stop": "error", "error": "adapter failed"}}}
        self.assertEqual(push.advance(app, w), "")
        self.assertEqual(store.read()[w]["job"]["name"], "first")
        sup.call.assert_not_called()
        pool.message(store, w, "additional instructions")
        self.assertEqual(push.advance(app, w), "")
        sup.call.assert_not_called()
        control.carry_on(app, w, "please retry")
        self.assertEqual(sup.call.call_args.kwargs["job"]["name"], "first")
        self.assertIn("additional instructions", sup.call.call_args.kwargs["text"])
        self.assertIn("please retry", sup.call.call_args.kwargs["text"])
        control.end(app, w)
        self.assertEqual(store.read()[w]["job"]["name"], "next")

    def test_a_cancelled_turn_leaves_its_job_open(self):
        from unittest.mock import Mock
        from acppool import control, pool, push
        store, sup = pool.MemoryStore(), Mock()
        app = push.App(store, sup)  # the simplest app: a job is over when its turn ends
        w = pool.join(store, set(), "/tmp", names=["w"])
        pool.assign(store, w, "work", "first", "first", taken="now")
        pool.queue(store, w, "work", "next")
        live = {"state": "busy", "turn": {"began": "2026-01-01T00:00:00+00:00", "stop": None}}
        sup.agents.side_effect = lambda: {w: live}
        control.interrupt(app, w)
        self.assertEqual(sup.call.call_args.args, ("cancel",))
        live.update(state="idle", turn={**live["turn"], "stop": "cancelled"})
        control.hold(app, w, False)
        self.assertEqual(store.read()[w]["job"]["name"], "first")  # stopped, not done: the next stays queued
        self.assertEqual(pool.workers(store, {w: live})[0]["status"], "stopped")
        control.carry_on(app, w)
        self.assertIn("Carry on with your job", sup.call.call_args.kwargs["text"])
        live["turn"] = {**live["turn"], "stop": "end_turn"}
        self.assertEqual(push.advance(app, w), "job")
        self.assertEqual(store.read()[w]["job"]["name"], "next")

    def test_a_slow_agent_holds_only_its_own_advance_and_the_lock_taken_whole_holds_them_all(self):
        import threading
        from acppool import pool, push
        answers, asked = threading.Event(), []
        self.addCleanup(answers.set)

        class Supervisor:
            def call(self, op, **args):
                asked.append(args["name"])
                if args["name"] == "a":
                    answers.wait(5)
                return {}

            def agents(self):
                return {n: {"state": "idle"} for n in ("a", "b")}

        store = pool.MemoryStore()
        app = push.App(store, Supervisor())
        for n in ("a", "b"):
            pool.join(store, set(), "/x", names=[n])
            pool.queue(store, n, "task", n)
        slow = threading.Thread(target=push.advance, args=(app, "a"))
        slow.start()
        for _ in range(200):
            if asked:
                break
            time.sleep(0.01)
        self.assertEqual(push.advance(app, "b"), "job")  # not behind a's
        taken, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def whole():
            with push.LOCK:
                taken.set()
                release.wait(5)

        holder = threading.Thread(target=whole)
        holder.start()
        self.assertFalse(taken.wait(0.1))  # taken whole, it waits for the advance under way
        answers.set()
        slow.join(5)
        self.assertTrue(taken.wait(5))
        later = threading.Thread(target=push.advance, args=(app, "b"))
        later.start()
        later.join(0.1)
        self.assertTrue(later.is_alive())  # and keeps every other out
        release.set()
        later.join(5)
        holder.join(5)
        self.assertFalse(later.is_alive() or holder.is_alive())
        self.assertTrue(store.read()["a"]["job"]["taken"])

    def test_the_push_passes_over_a_worker_whose_advance_has_not_returned(self):
        import threading
        from acppool import pool, push
        answers = threading.Event()
        self.addCleanup(answers.set)

        class Supervisor:
            def call(self, op, **args):
                if args["name"] == "a":
                    answers.wait(5)
                return {}

            def agents(self):
                return {n: {"state": "idle"} for n in ("a", "b")}

        store = pool.MemoryStore()
        app = push.App(store, Supervisor())
        for n in ("a", "b"):
            pool.join(store, set(), "/x", names=[n])
            pool.queue(store, n, "task", n)
        stop, errors = threading.Event(), []
        self.addCleanup(stop.set)
        t = threading.Thread(target=push.run, args=(lambda: app, 0.01, stop, errors.append))
        t.start()
        taken = lambda n: store.read()[n].get("run") == n  # its run stays once its job was sent
        for _ in range(300):
            if taken("b"):
                break
            time.sleep(0.01)
        self.assertEqual((taken("b"), taken("a")), (True, False))
        answers.set()
        for _ in range(300):
            if taken("a"):
                break
            time.sleep(0.01)
        stop.set()
        t.join(2)
        self.assertEqual((taken("a"), errors, t.is_alive()), (True, [], False))

    def test_ending_a_job_not_acknowledged_goes_by_whether_its_prompt_reached_the_agent(self):
        from unittest.mock import Mock
        from acppool import control, pool, push
        store, sup = pool.MemoryStore(), Mock()
        app = push.App(store, sup)
        w = pool.join(store, set(), "/tmp", names=["w"])

        def prepared(name, dispatch):
            pool.assign(store, w, "work", name, name)
            with store.changing() as p:
                p[w]["job"]["_dispatch"] = {"id": dispatch, "text": name, "job": {"kind": "work", "name": name, "run": name},
                                            "marks": {}, "before": None, "messages": []}

        prepared("first", "d1")  # it reached the agent, whose turn is of it; the store never heard
        sup.agents.return_value = {w: {"state": "busy", "turn": {"began": "t", "stop": None, "dispatch": "d1"}}}
        control.end(app, w)
        self.assertTrue(store.read()[w]["job"]["ended"])  # kept: it ends with its turn
        sup.call.assert_not_called()
        sup.agents.return_value = {w: {"state": "idle", "turn": {"began": "t", "stop": "end_turn", "dispatch": "d1"}}}
        self.assertEqual(push.advance(app, w), "job")  # acknowledged: the supervisor takes d1 once
        push.advance(app, w)
        self.assertIsNone(store.read()[w]["job"])
        prepared("second", "d2")  # this one did not: the agent's latest turn is still d1's
        sent = sup.call.call_count
        control.end(app, w)
        self.assertIsNone(store.read()[w]["job"])
        self.assertEqual(sup.call.call_count, sent)  # gone back unsent

    def test_what_the_push_sends_is_taken_once_and_messages_sent_again_are_the_same_ones(self):
        from unittest.mock import Mock
        from acppool import control, pool, push
        store, sup = pool.MemoryStore(), Mock()
        app = push.App(store, sup)
        w = pool.join(store, set(), "/tmp", names=["w"])
        sup.agents.return_value = {w: {"state": "idle", "session": "s1"}}
        sup.call.return_value = {}
        pool.ask(store, w, "which?")
        q = store.read()[w]["question"]["id"]
        control.answer(app, w, "A", q)
        self.assertEqual(sup.call.call_args.kwargs["dispatch"], f"answer-{q}")
        pool.message(store, w, "one")
        sup.call.side_effect = RuntimeError("no supervisor")
        self.assertEqual(push.advance(app, w), "")
        marked = store.read()[w]["inbox"][0]["dispatch"]
        pool.message(store, w, "two")
        sup.call.side_effect = None
        self.assertEqual(push.advance(app, w), "messages")
        again = sup.call.call_args.kwargs
        self.assertEqual((again["text"], again["dispatch"]), ("Message from the pool: one", marked))
        self.assertEqual(push.advance(app, w), "messages")  # what came meanwhile goes in the next
        self.assertEqual(sup.call.call_args.kwargs["text"], "Message from the pool: two")
        self.assertNotEqual(sup.call.call_args.kwargs["dispatch"], marked)
        self.assertEqual(store.read()[w]["inbox"], [])

    def test_a_worker_is_compacted_with_its_kinds_own_prompt_or_not_at_all(self):
        from unittest.mock import Mock
        from acppool import control, pool, push
        store, sup = pool.MemoryStore(), Mock()
        app = push.App(store, sup)
        w = pool.join(store, set(), "/tmp", names=["w"])
        sup.call.return_value = {}
        sup.agents.return_value = {w: {"state": "idle", "agent": "custom", "compact": None}}
        with self.assertRaisesRegex(ValueError, "custom that has no compaction"):
            control.compact(app, w)
        pool.mark(store, w, "compactDue", True)
        self.assertEqual(push.advance(app, w), "")
        sup.call.assert_not_called()
        sup.agents.return_value = {w: {"state": "idle", "session": "s1", "compact": "/squash"}}
        self.assertEqual(push.advance(app, w), "compact")
        self.assertEqual((sup.call.call_args.kwargs["text"], sup.call.call_args.kwargs["dispatch"]), ("/squash", "compact-s1-"))
        self.assertFalse(store.read()[w]["compactDue"])
        sup.agents.return_value = {w: {"state": "idle"}}  # a supervisor from before kinds said: as it was
        control.compact(app, w)
        self.assertEqual(sup.call.call_args.kwargs["text"], "/compact")

    def test_the_pools_stamps_carry_their_offset_and_one_without_reads_as_local_time(self):
        import datetime
        from acppool import pool
        store = pool.MemoryStore()
        w = pool.join(store, set(), "/tmp", names=["w"])
        pool.assign(store, w, "work", "first", "first")
        pool.ask(store, w, "which?")
        pool.message(store, w, "hi")
        m = store.read()[w]
        for at in (m["joined"], m["job"]["at"], m["question"]["at"], m["inbox"][0]["at"]):
            self.assertIsNotNone(datetime.datetime.fromisoformat(at).utcoffset(), at)
        self.assertIsNone(datetime.datetime.fromisoformat(pool.now()).utcoffset())  # an app's own events stay as they were
        ago = datetime.datetime.now().astimezone() - datetime.timedelta(seconds=90)
        for at in (ago.isoformat(timespec="seconds"), ago.replace(tzinfo=None).isoformat(timespec="seconds"),
                   ago.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")):
            self.assertAlmostEqual(pool.age(at), 90, delta=2, msg=at)  # with its offset, without one, in another zone
        # a record from before stamps carried an offset, beside the supervisor's, which always did
        with store.changing() as p:
            p[w]["job"]["taken"] = "2026-01-01T10:00:00"
            p[w]["question"] = None
            p[w]["waiting"] = {"pid": 1, "born": "x", "what": "a run", "at": "2026-01-01T10:00:05"}
            p["v"] = {**p[w], "name": "v", "joined": "2020-01-01T00:00:00"}
        turn = lambda at: {"turn": {"began": datetime.datetime.fromisoformat(at).astimezone().isoformat(), "stop": "end_turn"}}
        self.assertFalse(pool.replied(store.read()[w], turn("2026-01-01T10:00:05")))  # the turn that started the run
        self.assertTrue(pool.replied(store.read()[w], turn("2026-01-01T10:00:06")))
        self.assertEqual([x["name"] for x in pool.workers(store, {})], ["v", "w"])  # by when they joined, either form

    def test_takeback_checks_execution_state_and_withdraws_an_old_question(self):
        from unittest.mock import Mock
        from acppool import control, pool, push
        store, sup = pool.MemoryStore(), Mock()
        app = push.App(store, sup)
        w = pool.join(store, set(), "/tmp", names=["w"])
        pool.assign(store, w, "work", "first", "first", taken="now")
        pool.ask(store, w, "Proceed?")
        pool.mark(store, w, "waiting", {"pid": 123})
        pool.queue(store, w, "work", "next")
        sup.agents.return_value = {w: {"state": "busy"}}
        with self.assertRaisesRegex(ValueError, "mid-turn"):
            control.takeback(app, w)
        self.assertEqual(store.read()[w]["job"]["name"], "first")
        sup.agents.return_value = {w: {"state": "idle"}}
        sup.call.side_effect = lambda op, **args: args["while_idle"]() if op == "reserve" else {}
        control.takeback(app, w)
        worker = store.read()[w]
        self.assertEqual((worker["job"]["name"], worker["question"], worker["waiting"]), ("next", None, None))

    def test_stale_answers_and_buffered_answers_after_session_controls(self):
        from unittest.mock import Mock
        from acppool import control, pool, push
        for op in (control.clear, control.reset, control.drop):
            with self.subTest(op=op.__name__):
                store, sup = pool.MemoryStore(), Mock()
                app = push.App(store, sup)
                w = pool.join(store, set(), "/tmp", names=["w"])
                pool.assign(store, w, "work", "first", "first", taken="now")
                sup.agents.return_value = {w: {"state": "idle"}}
                def call(op, **args):
                    self.assertNotEqual(op, "prompt")
                    if "before_reset" in args:
                        args["before_reset"]()
                    return {}
                sup.call.side_effect = call
                pool.ask(store, w, "Which?")
                old = store.read()[w]["question"]["id"]
                pool.ask(store, w, "Which?")
                with self.assertRaisesRegex(ValueError, "different question"):
                    control.answer(app, w, "old answer", old)
                pool.answer(store, w, "new answer", store.read()[w]["question"]["id"])
                op(app, w)
                self.assertIsNone(store.read()[w]["question"])

    def test_answer_delivery_preserves_a_followup_question(self):
        from unittest.mock import Mock
        from acppool import pool, push
        store, sup = pool.MemoryStore(), Mock()
        name = pool.join(store, set(), "/tmp", names=["w"])
        pool.ask(store, name, "Continue?")
        first = store.read()[name]["question"]["id"]
        pool.answer(store, name, "yes", first)
        sup.agents.return_value = {name: {"state": "idle"}}
        sup.call.side_effect = lambda *args, **kwargs: pool.ask(store, name, "Continue?")
        self.assertEqual(push.advance(push.App(store, sup), name), "answer")
        followup = store.read()[name]["question"]
        self.assertNotEqual(followup["id"], first)
        self.assertIsNone(followup["answer"])

    def test_reset_timeout_leaves_work_and_files_alone(self):
        from unittest.mock import Mock, patch
        from acppool import control, pool, push
        store, sup = pool.MemoryStore(), Mock()
        name = pool.join(store, set(), "/tmp", names=["w"])
        pool.assign(store, name, "task", "j", "brief")
        app = push.App(store, sup)
        app.undo = Mock()
        sup.agents.return_value = {name: {"state": "busy"}}
        with patch("acppool.control.time.sleep"), self.assertRaisesRegex(ValueError, "did not stop"):
            control.reset(app, name)
        sup.call.assert_called_once_with("cancel", name=name)
        app.undo.assert_not_called()
        self.assertEqual(store.read()[name]["job"]["name"], "j")

    def test_a_sqlite_store_writes_a_change_whole_or_not_at_all(self):
        from acppool import pool
        d = Path(tempfile.mkdtemp(prefix="acppool-"))
        self.addCleanup(shutil.rmtree, d, True)
        store = pool.SqliteStore(d / "pool.db")
        w = pool.join(store, set(), "/x", names=["w"])
        with self.assertRaises(RuntimeError), store.changing() as p:
            p[w]["held"] = True
            raise RuntimeError
        self.assertNotIn("held", store.read()[w])
        pool.hold(store, w, True)
        self.assertTrue(pool.SqliteStore(d / "pool.db").read()[w]["held"])


    def test_a_sqlite_store_first_opened_by_two_threads_at_once_prepares_its_file_once(self):
        import threading
        from acppool import pool
        d = Path(tempfile.mkdtemp(prefix="acppool-"))
        self.addCleanup(shutil.rmtree, d, True)
        errors = []
        for i in range(50):  # unguarded, about one run in five found the file locked
            store, go = pool.SqliteStore(d / f"{i}.db"), threading.Barrier(2)

            def first(use):
                go.wait()
                try:
                    use()
                except Exception as e:  # noqa: BLE001
                    errors.append(e)

            ts = [threading.Thread(target=first, args=(store.read,)),
                  threading.Thread(target=first, args=(lambda: pool.join(store, set(), "/x"),))]
            for t in ts:
                t.start()
            for t in ts:
                t.join(10)
        self.assertEqual(errors, [])

    def test_a_json_store_keeps_the_pool_for_every_process_and_writes_only_a_change(self):
        from acppool import pool
        d = Path(tempfile.mkdtemp(prefix="acppool-"))
        self.addCleanup(shutil.rmtree, d, True)
        store = pool.JsonStore(d / "pool.json")
        self.assertEqual(store.read(), {})
        w = pool.join(store, set(), "/x", names=["w"])
        mtime = (d / "pool.json").stat().st_mtime_ns
        with store.changing():
            pass
        self.assertEqual((d / "pool.json").stat().st_mtime_ns, mtime)
        pool.hold(store, w, True)
        self.assertTrue(pool.JsonStore(d / "pool.json").read()[w]["held"])

    def test_uploads_are_kept_once_and_read_into_the_prompt(self):
        import base64
        from acppool.uploads import Uploads
        d = Path(tempfile.mkdtemp(prefix="acppool-"))
        self.addCleanup(shutil.rmtree, d, True)
        up = Uploads(d)
        png = up.save("shot.png", "image/png", base64.b64encode(b"\x89PNG fake").decode())
        pdf = up.save("spec.pdf", "application/pdf", base64.b64encode(b"%PDF").decode())
        self.assertEqual(up.save("again.png", "image/png", base64.b64encode(b"\x89PNG fake").decode())["id"], png["id"])
        blocks = up.prompt(f"look {png['link']} and {pdf['link']} and ![gone](upload:0123456789abcdef.png)")
        self.assertEqual([b["type"] for b in blocks], ["text", "image"])
        self.assertIn(str(d / pdf["id"]), blocks[0]["text"])
        self.assertIn("no longer kept", blocks[0]["text"])
        self.assertEqual(len(up.prompt(png["link"], images=False)), 1)  # an agent that reads no images gets the path alone
        self.assertIsNone(up.path_of("../pool.db"))
        with self.assertRaises(ValueError):
            up.save("x", "", "not base64!")

    def test_turns_are_read_from_the_logs_once_each(self):
        from acppool import sessions
        d = Path(tempfile.mkdtemp(prefix="acppool-"))
        self.addCleanup(shutil.rmtree, d, True)
        log = d / "w.jsonl"
        lines = [{"kind": "prompt", "at": "2026-11-18T10:00:05+00:00", "text": "go"},
                 {"kind": "turn", "at": "2026-11-18T10:01:00+00:00", "stop": "end_turn", "cost": 0.5,
                  "usage": {"inputTokens": 3, "outputTokens": 4}}]
        log.write_text("".join(json.dumps(e) + "\n" for e in lines) + '{"kind": "tu')  # the last line still being written
        got, read = sessions.turns_since(d, {})
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["agent"], got[0]["began"], got[0]["models"]),
                         ("w", sessions.local("2026-11-18T10:00:05+00:00"), {"?": [3, 0, 0, 4]}))
        self.assertEqual(sessions.turns_since(d, read)[0], [])
        with log.open("a") as f:
            f.write('rn", "at": "2026-11-18T10:02:00+00:00", "models": [{"model": "m", "token_count": {"outputTokens": 9}}]}\n')
        self.assertEqual(sessions.turns_since(d, read)[0][0]["models"], {"m": [0, 0, 0, 9]})
        codex = {"models": [{"model": "c", "token_count": {"inputTokens": 1, "cacheWriteInputTokens": 2, "cachedInputTokens": 3, "outputTokens": 4}}]}
        self.assertEqual(sessions.tokens(codex), {"c": [1, 2, 3, 4]})

    def test_an_npm_adapter_is_found_when_an_agent_starts(self):
        import os
        from unittest import mock
        from acppool import adapters, mcp
        d = Path(tempfile.mkdtemp(prefix="acppool-"))
        self.addCleanup(shutil.rmtree, d, True)
        command = adapters.npm(d, "@x/agent", var="TEST_NODE")
        with mock.patch.dict(os.environ, {"TEST_NODE": "/bin/node"}):
            with self.assertRaisesRegex(RuntimeError, "npm install"):
                command()
            (d / "node_modules" / "@x" / "agent" / "dist").mkdir(parents=True)
            (d / "node_modules" / "@x" / "agent" / "dist" / "index.js").write_text("")
            self.assertEqual(command(), ["/bin/node", str(d / "node_modules/@x/agent/dist/index.js")])
        with mock.patch.dict(os.environ, {"HOME": "/h"}):
            s = mcp.server("app", d / "tools.py", {"APP_AGENT": "w"}, passed=("HOME", "NOT_SET"))
        self.assertEqual(s["env"], [{"name": "APP_AGENT", "value": "w"}, {"name": "HOME", "value": "/h"}])


    def test_a_log_reads_as_compact_steps(self):
        from acppool import client
        log = [{"kind": "session", "at": "1"}, {"kind": "prompt", "at": "2", "text": "do\n  it"},
               {"kind": "tool", "at": "3", "id": "t", "name": "Bash", "title": "`ls`"},
               {"kind": "tool_done", "at": "4", "id": "t", "status": "failed", "output": '[{"type": "text", "text": "no such"}]'},
               {"kind": "tool_done", "at": "4", "id": "u", "status": "completed", "output": ""},
               {"kind": "tool", "at": "4", "id": "v", "name": "ToolSearch", "title": "ToolSearch"}, {"kind": "message", "at": "5", "text": "x" * 700}, {"kind": "thought", "at": "5", "text": "hm"},
               {"kind": "permission", "at": "6", "tool": "Write"}, {"kind": "crashed", "at": "7"}]
        got = client.steps(log)
        self.assertEqual([(s["kind"], s["text"][:20]) for s in got],
                         [("human", "do it"), ("tool", "Bash: `ls`"), ("error", "no such"), ("tool", "ToolSearch"), ("say", "x" * 20),
                          ("sys", "asks permission: Wri"), ("sys", "crashed")])
        self.assertEqual(len(got[4]["text"]), 601)

class AskSeveral(unittest.TestCase):
    """Several questions go in one ask, answered together; one alone is asked as one."""

    def test_questions_parse_and_check(self):
        from acppool.mcp import questions
        qs = [{"question": "a?", "options": ["x", "y"], "recommend": "B"}, {"question": "b?"}]
        text, options, rec, parts = questions({"question": "the context", "questions": qs})
        self.assertEqual((text, options, rec), ("the context", [], None))
        self.assertEqual(parts, [{"text": "a?", "options": ["x", "y"], "recommend": "B"}, {"text": "b?", "options": [], "recommend": None}])
        self.assertEqual(questions({"question": "ctx", "questions": qs[:1]}), ("ctx\n\na?", ["x", "y"], "B", []))
        with self.assertRaises(ValueError):
            questions({"question": "", "questions": [{"question": "a?", "options": ["x"], "recommend": "C"}, {"question": "b?"}]})
        with self.assertRaises(ValueError):
            questions({"question": "ctx", "options": ["x"], "questions": qs})
