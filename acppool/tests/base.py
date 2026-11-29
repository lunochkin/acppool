"""A supervisor on a short socket, with one fake agent `w` started in a temporary folder: the fixture the supervisor's
tests run on, and an app's push tests too (`make_config` gives the app's own)."""

import asyncio
import dataclasses
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from acppool import client, supervisor
from acppool.claude import claude

FAKE = Path(__file__).with_name("fake_agent.py")


class SupervisorCase(unittest.TestCase):
    def make_config(self, folder: Path) -> supervisor.Config:
        """The supervisor's configuration, its state in the test's folder; the fake kind and Claude's (never started
        here, for what only Claude's has) are added to its kinds."""
        return supervisor.Config.under(folder, kinds={})

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.fake = supervisor.Kind(command=lambda: [sys.executable, str(FAKE)], steer="_session/steering")
        base = self.make_config(Path(self.dir.name))
        self.config = dataclasses.replace(base, kinds={"claude": claude(lambda: ["false"]), **base.kinds, "fake": self.fake},
                                          backoff=0.05)
        self.config.agents.unlink(missing_ok=True)
        shutil.rmtree(self.config.logs, ignore_errors=True)
        self.sock = Path(tempfile.mkdtemp(prefix="agentd-", dir="/tmp")) / "s.sock"  # short: a Unix socket path is capped
        self.serve()
        self.call("start", name="w", agent="fake", cwd=self.dir.name)

    def serve(self):
        self.loop, self.stop = asyncio.new_event_loop(), asyncio.Event()
        self.thread = threading.Thread(target=self.loop.run_until_complete,
                                       args=(supervisor.Supervisor(self.config).serve(self.sock, self.stop),), daemon=True)
        self.thread.start()
        self.until(self.answers)

    def answers(self) -> bool:
        """Whether the supervisor takes commands: its socket's file is there a moment before it listens."""
        try:
            return bool(self.call("status"))
        except (RuntimeError, OSError):
            return False

    def halt(self):
        self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(10)
        self.loop.close()

    def tearDown(self):
        self.halt()
        self.dir.cleanup()
        shutil.rmtree(self.sock.parent, ignore_errors=True)

    def call(self, op, **kw):
        return client.call(self.sock, op, 10, **kw)

    def live(self) -> dict:
        return client.agents(self.config.agents)

    def until(self, ok, seconds=5):
        end = time.time() + seconds
        while not ok():
            if time.time() > end:
                self.fail(f"timed out; agents: {self.live()}")
            time.sleep(0.02)

    def state(self, s):
        self.until(lambda: self.live().get("w", {}).get("state") == s)

    def events(self, offset: int = 0):
        return client.events(self.config.logs, "w", offset)

    def log(self):
        return self.events()[0]

    def events_of(self, name: str) -> list[dict]:
        return client.events(self.config.logs, name, 0)[0]
