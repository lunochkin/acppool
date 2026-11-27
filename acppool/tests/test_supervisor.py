"""The supervisor over a fake ACP agent: turns, steering, cancel, permissions, crashes, restarts."""

from acppool import supervisor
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

    def test_a_permission_waits_for_its_answer(self):
        self.call("prompt", name="w", text="ask")
        self.state("asking")
        self.assertEqual([o["id"] for o in self.live()["w"]["permission"]["options"]], ["yes", "no"])
        with self.assertRaisesRegex(RuntimeError, "no option"):
            self.call("answer", name="w", option="maybe")
        self.call("answer", name="w", option="yes")
        self.state("idle")
        self.assertIn("allowed:yes", [e.get("text") for e in self.log()])
        self.assertIsNone(self.live()["w"]["permission"])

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
