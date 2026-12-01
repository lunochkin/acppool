"""The supervisor over a fake ACP agent: turns, steering, cancel, permissions, crashes, restarts."""

import dataclasses
import json
import os
import time

from acppool import claude, supervisor
from acppool.tests.base import SupervisorCase


class Supervising(SupervisorCase):
    """The agents' supervisor over a fake ACP agent: turns, steering, cancel, permissions, crashes, restarts."""

    def test_how_a_turn_ended_is_kept_with_the_agent(self):
        self.state("idle")
        self.call("prompt", name="w", text="hi")
        self.until(lambda: (self.live()["w"].get("turn") or {}).get("stop") == "end_turn")
        self.call("prompt", name="w", text="slow")
        self.state("busy")
        self.assertIsNone(self.live()["w"]["turn"]["stop"])
        self.call("cancel", name="w")
        self.until(lambda: self.live()["w"]["turn"]["stop"] == "cancelled")

    def test_a_prompt_runs_one_turn_and_logs_it(self):
        self.state("idle")
        self.call("prompt", name="w", text="hi")
        self.until(lambda: any(e["kind"] == "turn" for e in self.log()))
        self.state("idle")
        self.assertEqual([e["kind"] for e in self.log()], ["session", "prompt", "tool", "tool_done", "message", "turn"])
        self.assertEqual(self.log()[4]["text"], "echo:hi")
        self.assertEqual(self.live()["w"]["usage"], {"used": 5, "size": 100, "cost": {"amount": 0.25, "currency": "USD"}})
        _, offset = self.events()
        self.assertEqual(self.events(offset), ([], offset))

    def test_a_turn_logs_what_it_added_to_the_sessions_cost(self):
        self.state("idle")
        for text in ("a", "b"):
            self.call("prompt", name="w", text=text)
            self.until(lambda: [e["kind"] for e in self.log()].count("turn") == ("a", "b").index(text) + 1)
        self.assertEqual([e["cost"] for e in self.log() if e["kind"] == "turn"], [0.25, 0.25])

    def test_a_busy_agent_is_steered_or_cancelled_not_prompted(self):
        self.call("prompt", name="w", text="slow")
        self.state("busy")
        with self.assertRaisesRegex(RuntimeError, "busy"):
            self.call("prompt", name="w", text="more")
        self.assertEqual(self.call("steer", name="w", text="x")["outcome"], "injected")
        self.state("idle")
        self.assertIn("steered:x", [e.get("text") for e in self.log()])
        self.call("prompt", name="w", text="slow")
        self.state("busy")
        self.call("cancel", name="w")
        self.state("idle")
        self.assertEqual(self.log()[-1]["stop"], "cancelled")

    def test_failed_busy_write_leaves_dispatch_retryable(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        async def run():
            sup = supervisor.Supervisor(self.config)
            agent = supervisor.Agent(sup, "write-test", "fake", self.dir.name)
            agent.state = "idle"
            agent.turn = AsyncMock()
            with patch.object(sup, "save", side_effect=OSError("write failed")):
                with self.assertRaisesRegex(OSError, "write failed"):
                    await agent.prompt("work", dispatch="id")
            self.assertEqual(agent.state, "idle")
            self.assertEqual(agent.accepted_dispatches(), set())
            self.assertEqual(self.events_of("write-test"), [])
            with patch.object(sup, "save"):
                await agent.prompt("work", dispatch="id")
                await agent.prompt("work", dispatch="id")
                await asyncio.sleep(0)
            agent.turn.assert_awaited_once_with("work")
        asyncio.run(run())

    def test_recovery_between_busy_write_and_prompt_log_is_interrupted(self):
        self.halt()
        known = json.loads(self.config.agents.read_text())
        known["w"].update(state="busy", turn={"began": supervisor.now(), "stop": None, "dispatch": "pending"})
        self.config.agents.write_text(json.dumps(known))
        self.serve()
        self.state("idle")
        self.call("prompt", name="w", text="work", dispatch="pending")
        self.assertEqual(self.live()["w"]["turn"]["stop"], "interrupted")
        self.assertFalse(any(e["kind"] == "prompt" for e in self.log()))

    def test_dispatch_retry_after_supervisor_restart_is_acknowledged_once(self):
        self.call("prompt", name="w", text="first", dispatch="one")
        self.state("idle")
        self.call("prompt", name="w", text="second", dispatch="two")
        self.state("idle")
        self.halt()
        self.serve()
        self.state("idle")
        self.call("prompt", name="w", text="first", dispatch="one")
        self.assertEqual([e["dispatch"] for e in self.log() if e["kind"] == "prompt"], ["one", "two"])

    def test_reset_reserves_worker_for_undo_and_releases_on_disconnect(self):
        def check_reserved():
            self.assertEqual(self.live()["w"]["state"], "switching")
            for op, args in [("prompt", {"text": "other"}), ("resume", {"session": "other"}), ("reset", {})]:
                with self.assertRaisesRegex(RuntimeError, "switching"):
                    self.call(op, name="w", **args)
        def refuse():
            check_reserved()
            raise ValueError("undo failed")
        old = self.live()["w"]["session"]
        self.call("reserve", name="w", while_idle=check_reserved)
        self.assertEqual(old, self.live()["w"]["session"])
        with self.assertRaisesRegex(ValueError, "undo failed"):
            self.call("reset", name="w", before_reset=refuse)
        self.state("idle")
        self.assertEqual(old, self.live()["w"]["session"])
        new = self.call("reset", name="w", before_reset=check_reserved)["session"]
        self.assertNotEqual(old, new)
        self.state("idle")

    def test_resume_reserves_the_worker_and_target_until_restore_finishes(self):
        import asyncio
        from unittest.mock import Mock

        async def overlap():
            sup = supervisor.Supervisor(self.config)
            sup.save = Mock()
            for name in ("first", "second"):
                agent = supervisor.Agent(sup, name, "fake", self.dir.name, session=name)
                sup.agents[name] = agent
                agent.state = "idle"
            started, release = asyncio.Event(), asyncio.Event()
            async def restore(session):
                started.set()
                await release.wait()
                raise RuntimeError("restore failed")
            sup.agents["first"].restore = restore
            task = asyncio.create_task(sup.handle({"op": "resume", "name": "first", "session": "target"}))
            await started.wait()
            try:
                with self.assertRaisesRegex(RuntimeError, "switching"):
                    await sup.handle({"op": "prompt", "name": "first", "text": "other"})
                with self.assertRaisesRegex(RuntimeError, "another agent"):
                    await sup.handle({"op": "resume", "name": "second", "session": "target"})
            finally:
                release.set()
            with self.assertRaisesRegex(RuntimeError, "restore failed"):
                await task
            self.assertEqual(sup.agents["first"].session, "first")
            self.assertEqual(sup.agents["first"].state, "idle")
            self.assertIsNone(sup.agents["first"].target_session)
        asyncio.run(overlap())

    def test_a_permission_waits_for_its_answer(self):
        self.call("prompt", name="w", text="ask")
        self.state("asking")
        allow, deny = self.live()["w"]["permission"]["options"]
        self.assertEqual([allow["name"], deny["name"]], ["Allow", "Deny"])
        self.assertEqual(self.live()["w"]["permission"]["call"], "t9")  # the call it asks about, by its id
        with self.assertRaisesRegex(RuntimeError, "no option"):
            self.call("answer", name="w", option="maybe")
        self.call("answer", name="w", option=allow["id"])
        self.state("idle")
        self.assertIn("allowed:yes", [e.get("text") for e in self.log()])
        self.assertIsNone(self.live()["w"]["permission"])

    def test_overlap_and_stale_permission_answers(self):
        self.call("prompt", name="w", text="ask twice")
        self.until(lambda: sum(e["kind"] == "permission" for e in self.log()) == 2)
        first = self.live()["w"]["permission"]
        self.assertEqual(first["call"], "t9")
        allow = first["options"][0]["id"]
        self.call("answer", name="w", option=allow)
        second = self.live()["w"]["permission"]
        self.assertEqual(second["call"], "t10")
        with self.assertRaisesRegex(RuntimeError, "no option"):
            self.call("answer", name="w", option=allow)
        self.call("answer", name="w", option=second["options"][1]["id"])
        self.state("idle")
        self.assertIn("1000:yes1001:no", [e.get("text") for e in self.log()])

    def test_cancel_replies_to_every_pending_permission(self):
        self.call("prompt", name="w", text="ask twice")
        self.until(lambda: sum(e["kind"] == "permission" for e in self.log()) == 2)
        self.call("cancel", name="w")
        self.state("idle")
        self.assertIn("1000:-1001:-", [e.get("text") for e in self.log()])

    def test_stop_during_restart_backoff(self):
        self.config.backoff = 0.3
        self.call("prompt", name="w", text="die")
        self.state("crashed")
        self.call("stop", name="w")
        time.sleep(0.4)
        self.assertEqual(self.live(), {})
        self.assertEqual(self.log()[-1]["kind"], "stopped")

    def test_a_crashed_agent_and_a_restarted_supervisor_resume_the_session(self):
        self.state("idle")
        first = self.live()["w"]["session"]
        self.call("prompt", name="w", text="die")
        self.until(lambda: "resumed" in [e["kind"] for e in self.log()])
        self.state("idle")
        self.halt()
        self.serve()
        self.until(lambda: [e["kind"] for e in self.log()].count("resumed") == 2)
        self.state("idle")
        self.assertEqual(self.live()["w"]["session"], first)
        fresh = self.call("reset", name="w")["session"]
        self.assertNotEqual(fresh, first)
        self.assertEqual(self.live()["w"]["session"], fresh)
        self.call("stop", name="w")
        self.assertEqual(self.live(), {})

    def test_chrome_restarts_the_adapter_on_the_same_session_and_outlives_a_restart(self):
        self.state("idle")
        with self.assertRaisesRegex(RuntimeError, "Claude's only"):
            self.call("chrome", name="w", on=True)
        self.fake.chrome = True
        first = self.live()["w"]["session"]
        self.call("prompt", name="w", text="slow")
        self.state("busy")
        with self.assertRaisesRegex(RuntimeError, "wait for its turn"):
            self.call("chrome", name="w", on=True)
        self.call("cancel", name="w")
        self.state("idle")
        self.call("chrome", name="w", on=True)
        self.state("idle")
        self.assertTrue(self.live()["w"]["chrome"])
        self.assertEqual(self.live()["w"]["session"], first)
        self.assertEqual([e["kind"] for e in self.log()][-2:], ["chrome", "resumed"])
        self.assertNotIn("crashed", [e["kind"] for e in self.log()])
        self.halt()
        self.serve()
        self.until(lambda: [e["kind"] for e in self.log()].count("resumed") == 2)
        self.assertTrue(self.live()["w"]["chrome"])

    def test_chrome_is_a_flag_on_claudes_session_only_when_on(self):
        a = supervisor.Agent(supervisor.Supervisor(self.config), "x", "claude", self.dir.name)
        self.assertNotIn("extraArgs", a.setup()["_meta"]["claudeCode"]["options"])
        a.chrome = True
        self.assertEqual(a.setup()["_meta"]["claudeCode"]["options"]["extraArgs"], {"chrome": ""})

    def test_rate_limits_are_kept_by_window_where_the_kind_reports_them(self):
        self.state("idle")
        self.call("prompt", name="w", text="a")
        self.until(lambda: "turn" in [e["kind"] for e in self.log()])
        self.assertFalse(self.config.rates.exists())  # the fake kind reads none
        self.fake.rate = claude.rate
        self.call("prompt", name="w", text="b")
        self.until(self.config.rates.exists)
        self.assertEqual(json.loads(self.config.rates.read_text())["five_hour"]["status"], "allowed")

    def test_a_crash_mid_turn_leaves_the_turn_interrupted(self):
        self.state("idle")
        self.call("prompt", name="w", text="slow")
        self.state("busy")
        os.kill(int(self.live()["w"]["session"][1:].split("-")[0]), 9)
        self.until(lambda: "resumed" in [e["kind"] for e in self.log()])
        self.state("idle")
        self.assertEqual(self.live()["w"]["turn"]["stop"], "interrupted")

    def test_a_session_that_cannot_be_resumed_starts_afresh_and_its_turn_counts_as_interrupted(self):
        self.state("idle")
        self.halt()
        known = json.loads(self.config.agents.read_text())
        known["w"]["session"] = "lost"
        self.config.agents.write_text(json.dumps(known))
        self.serve()
        self.state("idle")
        self.assertNotEqual(self.live()["w"]["session"], "lost")
        self.assertEqual(self.live()["w"]["turn"]["stop"], "interrupted")
        self.assertEqual(self.log()[-1]["why"], "lost")

    def test_extra_folders_go_with_every_session_and_outlive_a_restart(self):
        self.call("start", name="d", agent="fake", cwd=self.dir.name, dirs=["/tmp"])
        self.until(lambda: self.live().get("d", {}).get("state") == "idle")
        self.assertEqual(self.live()["d"]["dirs"], ["/tmp"])
        a = supervisor.Agent(supervisor.Supervisor(self.config), "x", "fake", self.dir.name, dirs=["/tmp"])
        self.assertEqual(a.setup()["additionalDirectories"], ["/tmp"])
        self.assertNotIn("additionalDirectories", supervisor.Agent(supervisor.Supervisor(self.config), "y", "fake", self.dir.name).setup())
        self.halt()
        self.serve()
        self.until(lambda: self.live().get("d", {}).get("state") == "idle")
        self.assertEqual(self.live()["d"]["dirs"], ["/tmp"])

    def test_a_kinds_variables_reach_its_adapter_and_an_agents_own_win(self):
        self.config.kinds["vars"] = dataclasses.replace(self.fake, env={"LABEL": "kind", "OTHER": "kind"})
        self.call("start", name="v", agent="vars", cwd=self.dir.name, env={"OTHER": "agent"})
        self.until(lambda: self.live().get("v", {}).get("state") == "idle")

        def said(name):
            n = [e["kind"] for e in self.events_of("v")].count("turn")
            self.call("prompt", name="v", text=f"env {name}")
            self.until(lambda: [e["kind"] for e in self.events_of("v")].count("turn") == n + 1)
            return [e for e in self.events_of("v") if e["kind"] == "message"][-1]["text"]

        self.assertEqual(said("LABEL"), "kind")
        self.assertEqual(said("OTHER"), "agent")

    def test_claudes_requests_carry_their_own_label_unless_told_otherwise(self):
        self.assertEqual(claude.claude(lambda: []).env, {"CLAUDE_CODE_ENTRYPOINT": claude.ENTRYPOINT})
        self.assertEqual(claude.claude(lambda: [], entrypoint="board").env, {"CLAUDE_CODE_ENTRYPOINT": "board"})
        self.assertEqual(claude.claude(lambda: [], entrypoint=None).env, {})

    def test_a_kinds_session_options_are_set_on_every_session_it_opens(self):
        self.config.kinds["opts"] = supervisor.Kind(command=self.fake.command, options={"mode": "auto", "model": "m"})
        self.call("start", name="o", agent="opts", cwd=self.dir.name)
        self.until(lambda: self.live().get("o", {}).get("state") == "idle")

        def options():
            n = [e["kind"] for e in self.events_of("o")].count("turn")
            self.call("prompt", name="o", text="options")
            self.until(lambda: [e["kind"] for e in self.events_of("o")].count("turn") == n + 1)
            return json.loads([e for e in self.events_of("o") if e["kind"] == "message"][-1]["text"])

        self.assertEqual(options(), {"mode": "auto", "model": "m"})
        self.call("reset", name="o")
        self.assertEqual(options(), {"mode": "auto", "model": "m"})
        self.halt()
        self.serve()  # a new adapter resumes the session: it starts at its own defaults again
        self.until(lambda: [e["kind"] for e in self.events_of("o")].count("resumed") == 1)
        self.until(lambda: self.live().get("o", {}).get("state") == "idle")
        self.assertEqual(options(), {"mode": "auto", "model": "m"})

    def options_of(self, name: str) -> dict:
        n = [e["kind"] for e in self.events_of(name)].count("turn")
        self.call("prompt", name=name, text="options")
        self.until(lambda: [e["kind"] for e in self.events_of(name)].count("turn") == n + 1)
        return json.loads([e for e in self.events_of(name) if e["kind"] == "message"][-1]["text"])

    def test_an_agents_settings_are_its_own_set_on_every_session_and_offered_as_the_adapter_lists_them(self):
        self.config.kinds["set"] = supervisor.Kind(command=self.fake.command, settings={"model": "model", "effort": "effort"})
        self.call("start", name="s", agent="set", cwd=self.dir.name, settings={"model": "big"})
        self.until(lambda: self.live().get("s", {}).get("state") == "idle")
        live = self.live()["s"]
        self.assertEqual(live["settings"], {"model": "big"})
        self.assertEqual(live["choices"]["model"]["value"], "big")
        self.assertEqual([o["value"] for o in live["choices"]["model"]["options"]], ["auto", "big", "small"])  # groups flattened
        self.assertEqual(live["choices"]["effort"]["value"], "medium")

        self.call("settings", name="s", settings={"effort": "high"})
        self.assertEqual(self.options_of("s"), {"model": "big", "effort": "high"})
        self.call("settings", name="s", settings={"model": "small"})  # the switch resets the effort: it is set again
        self.assertEqual(self.options_of("s"), {"model": "small", "effort": "high"})
        self.call("reset", name="s")
        self.assertEqual(self.options_of("s"), {"model": "small", "effort": "high"})
        self.call("settings", name="s", settings={"model": ""})  # back to the adapter's default
        self.assertEqual(self.live()["s"]["settings"], {"effort": "high"})
        self.assertEqual(self.options_of("s"), {"model": "auto", "effort": "high"})

        with self.assertRaisesRegex(RuntimeError, "no such value"):
            self.call("settings", name="s", settings={"model": "bad"})
        self.assertEqual(self.live()["s"]["settings"], {"effort": "high"})  # a refused value changes nothing
        with self.assertRaisesRegex(RuntimeError, "no setting speed"):
            self.call("settings", name="s", settings={"speed": "1"})

        self.halt()
        self.serve()  # a new adapter starts at its defaults: the settings are set again on the resumed session
        self.until(lambda: self.live().get("s", {}).get("state") == "idle")
        self.assertEqual(self.options_of("s"), {"effort": "high"})

    def test_a_setting_refused_on_a_later_session_is_dropped_and_the_agent_kept(self):
        self.config.kinds["set"] = supervisor.Kind(command=self.fake.command, settings={"model": "model"})
        self.call("start", name="s", agent="set", cwd=self.dir.name)
        self.until(lambda: self.live().get("s", {}).get("state") == "idle")
        self.halt()
        kept = json.loads(self.config.agents.read_text())
        kept["s"]["settings"] = {"model": "bad"}  # as a model the adapter no longer offers
        self.config.agents.write_text(json.dumps(kept))
        self.serve()
        self.until(lambda: self.live().get("s", {}).get("state") == "idle")
        self.assertEqual(self.live()["s"]["settings"], {})
        self.assertEqual([e["value"] for e in self.events_of("s") if e["kind"] == "setting"], ["bad"])
        with self.assertRaisesRegex(RuntimeError, "no such value"):  # chosen at the start, it fails the start instead
            self.call("start", name="t", agent="set", cwd=self.dir.name, settings={"model": "bad"})

    def test_an_option_the_adapter_refuses_fails_the_start_with_its_reason(self):
        self.config.kinds["bad"] = supervisor.Kind(command=self.fake.command, options={"model": "bad"})
        with self.assertRaisesRegex(RuntimeError, "no such value"):
            self.call("start", name="b", agent="bad", cwd=self.dir.name)
        self.assertNotIn("b", self.live())  # a start that fails leaves no agent behind

    def test_grok_is_its_own_cli_and_a_message_during_its_turn_is_an_interjection(self):
        from acppool import grok
        os.environ["ACPPOOL_GROK_TEST"] = "/tmp/grok-bin"
        try:
            k = grok.grok(var="ACPPOOL_GROK_TEST", model="grok-4.7")
            self.assertEqual(k.command(), ["/tmp/grok-bin", "agent", "--no-leader", "stdio"])
        finally:
            del os.environ["ACPPOOL_GROK_TEST"]
        with self.assertRaisesRegex(RuntimeError, "no grok"):
            grok.argv(None, "ACPPOOL_GROK")
        plain = grok.grok(lambda: ["g"])
        self.assertEqual((plain.steer, plain.compact, plain.settings["effort"]), ("_x.ai/interject", "/compact", "reasoning_effort"))
        self.assertIsNone(plain.meta)
        self.assertEqual(plain.steer_params("s", [{"type": "text", "text": "hi"}, {"type": "image", "data": "x"}]),
                         {"sessionId": "s", "text": "hi", "content": [{"type": "text", "text": "hi"}, {"type": "image", "data": "x"}]})
        yolo = grok.grok(lambda: ["g"], yolo=True)
        agent = supervisor.Agent(supervisor.Supervisor(self.config), "x", "grok", self.dir.name)
        self.config.kinds["grok"] = yolo
        self.assertEqual(agent.setup()["_meta"], {"yoloMode": True})

        self.config.kinds["grok"] = grok.grok(self.fake.command)
        self.call("start", name="g", agent="grok", cwd=self.dir.name)
        self.until(lambda: self.live().get("g", {}).get("state") == "idle")
        self.call("prompt", name="g", text="slow")
        self.until(lambda: self.live()["g"]["state"] == "busy")
        self.assertEqual(self.call("steer", name="g", text="now")["outcome"], "queued")
        self.until(lambda: self.live()["g"]["state"] == "idle")
        self.assertIn("steered:now", [e.get("text") for e in self.events_of("g")])
        self.call("prompt", name="g", text="slow")
        self.until(lambda: self.live()["g"]["state"] == "busy")
        with self.assertRaisesRegex(RuntimeError, "noRunningTurn"):
            self.call("steer", name="g", text="late")

    def test_codex_works_in_its_folder_and_is_steered_as_claude_is(self):
        from acppool import codex
        k = codex.codex(lambda: ["codex-acp"])
        self.assertEqual((k.options, k.steer, k.chrome), ({"mode": "agent"}, "_session/steering", False))
        self.assertEqual(codex.codex(lambda: [], model="gpt-6.2-sol").options, {"mode": "agent", "model": "gpt-6.2-sol"})

    def test_a_steer_the_turn_no_longer_takes_is_refused_for_the_app_to_queue(self):
        self.state("idle")
        self.call("prompt", name="w", text="slow")
        self.state("busy")
        with self.assertRaisesRegex(RuntimeError, "noRunningTurn"):
            self.call("steer", name="w", text="late")  # the fake's turn "ended" just before it came
        self.assertNotIn("steer", [e["kind"] for e in self.log()])
        self.call("steer", name="w", text="now")
        self.until(lambda: any(e["kind"] == "turn" for e in self.log()))

    def test_an_agent_that_only_loads_a_session_takes_it_up_without_logging_its_history_again(self):
        import sys
        from acppool.tests.base import FAKE
        self.config.kinds["loader"] = supervisor.Kind(command=lambda: [sys.executable, str(FAKE), "--load-only"])
        self.call("start", name="l", agent="loader", cwd=self.dir.name)
        self.until(lambda: self.live().get("l", {}).get("state") == "idle")
        first = self.live()["l"]["session"]
        self.call("prompt", name="l", text="hi")
        self.until(lambda: any(e["kind"] == "turn" for e in self.events_of("l")))
        self.halt()
        self.serve()
        self.until(lambda: "resumed" in [e["kind"] for e in self.events_of("l")])
        self.until(lambda: self.live().get("l", {}).get("state") == "idle")
        self.assertEqual(self.live()["l"]["session"], first)
        self.assertEqual([e["text"] for e in self.events_of("l") if e["kind"] == "message"], ["echo:hi"])
        self.assertEqual(self.live()["l"]["usage"], {"used": 9, "size": 100})  # what it says of the session now is kept

    def test_claudes_own_options_go_with_the_app_tools_allowed(self):
        a = supervisor.Agent(supervisor.Supervisor(self.config), "x", "claude", self.dir.name)
        servers = [{"name": "pool"}]
        k = claude.claude(lambda: [], {"settingSources": ["project"], "allowedTools": ["Bash"]})
        self.assertEqual(k.meta(a, servers), {"claudeCode": {"options": {"allowedTools": ["mcp__pool", "Bash"], "settingSources": ["project"]}}})
        self.assertEqual(claude.claude(lambda: []).meta(a, servers), {"claudeCode": {"options": {"allowedTools": ["mcp__pool"]}}})

    def test_the_socket_is_the_users_alone(self):
        self.assertEqual(self.sock.stat().st_mode & 0o777, 0o600)

    def test_what_it_writes_is_the_users_alone_and_an_agents_environment_stays_with_it(self):
        self.call("start", name="e", agent="fake", cwd=self.dir.name, env={"TOKEN": "secret"})
        self.call("prompt", name="e", text="hi")
        self.until(lambda: self.live()["e"]["state"] == "idle")
        logs = self.config.logs
        for f in (self.config.agents, logs / "e.jsonl", logs / "e.stderr"):
            self.assertEqual(f.stat().st_mode & 0o777, 0o600, f.name)
        self.assertEqual(logs.stat().st_mode & 0o777, 0o700)
        self.assertNotIn("env", self.live()["e"])
        self.assertNotIn("env", self.call("status")["agents"]["e"])
        self.halt()
        self.serve()  # kept in its file all the same: the agent starts again with it
        self.until(lambda: self.live()["e"]["state"] == "idle")
        self.assertEqual(json.loads(self.config.agents.read_text())["e"]["env"], {"TOKEN": "secret"})

    def test_a_message_it_cannot_take_is_dropped_and_the_turn_goes_on(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.call("prompt", name="w", text="odd")
            self.until(lambda: (self.live()["w"].get("turn") or {}).get("stop") == "end_turn")
        self.state("idle")
        self.assertIn("an adapter's message dropped", said.getvalue())
        self.assertIn("echo:odd", [e.get("text") for e in self.log()])

    def test_between_its_adapters_an_agent_takes_no_prompt(self):
        import asyncio
        import dataclasses
        import sys
        from pathlib import Path
        from acppool.tests.base import FAKE
        folder = Path(self.dir.name) / "own"
        folder.mkdir()
        kind = supervisor.Kind(command=lambda: [sys.executable, str(FAKE)], chrome=True, compact="/squash")
        config = dataclasses.replace(supervisor.Config.under(folder), kinds={"fake": kind})
        self.assertIsNone(self.live()["w"]["compact"])

        async def scenario():
            sup = supervisor.Supervisor(config)
            await sup.handle({"op": "start", "name": "c", "agent": "fake", "cwd": self.dir.name})
            agent = sup.agents["c"]
            self.assertEqual(agent.public()["compact"], "/squash")
            close = agent.conn.close

            async def slowly():
                await asyncio.sleep(0.2)
                await close()

            agent.conn.close = slowly
            restarting = asyncio.create_task(sup.handle({"op": "chrome", "name": "c", "on": True}))
            await asyncio.sleep(0.05)
            with self.assertRaisesRegex(RuntimeError, "restarting its adapter"):
                await sup.handle({"op": "prompt", "name": "c", "text": "hi", "dispatch": "d1"})
            await restarting
            self.assertEqual((agent.state, agent.chrome), ("idle", True))
            await sup.handle({"op": "prompt", "name": "c", "text": "hi", "dispatch": "d1"})  # refused, so not taken: it runs now
            for _ in range(300):
                if agent.state == "idle":
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(agent.last["stop"], "end_turn")
            await agent.stop()

        asyncio.run(scenario())

    def test_a_client_still_connected_does_not_hold_its_shutdown(self):
        import socket
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(str(self.sock))
            s.sendall(b'{"op":"status"}\n')
            self.assertTrue(s.recv(65536))  # served, then left open, saying nothing
            self.loop.call_soon_threadsafe(self.stop.set)
            self.thread.join(4)
            self.assertFalse(self.thread.is_alive())
        self.loop.close()
        self.serve()
