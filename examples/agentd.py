"""The example board's supervisor: its state in examples/.board, its agent kinds, and the pool's own MCP tools (ask,
wait) given to every session. The board starts it when none answers; it outlives the board, and so do its turns.

    python3 examples/agentd.py
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))  # acppool itself, uninstalled

from acppool import claude, grok, supervisor
from acppool.tests.base import FAKE
from acppool.uploads import Uploads

STATE = Path(os.environ.get("ACPPOOL_EXAMPLE_STATE") or ROOT / ".board")  # another folder: another board, beside this one
DB = STATE / "pool.db"
UPLOADS = Uploads(STATE / "uploads")  # files attached to messages on the web board, sent to the agent as images
KINDS = {
    # npm install in examples/acp once. The worker leaves out your own Claude Code settings and CLAUDE.md, so it acts
    # the same on any machine, and may run commands and write files in its folder without asking.
    "claude": claude.installed(ROOT / "acp", options={"settingSources": ["project"], "allowedTools": ["Bash", "Write", "Edit"]}),
    "grok": grok.grok(),  # the grok CLI, signed in or with XAI_API_KEY; it asks before a tool runs
    "fake": supervisor.Kind(command=lambda: [sys.executable, str(FAKE)], steer="_session/steering"),  # echoes; no setup
    "demo": supervisor.Kind(command=lambda: [sys.executable, str(ROOT / "demo_agent.py")]),  # plays a short scripted job, for demos
}


def servers(name: str) -> list[dict]:
    """The pool's tools, ask and wait, for the agent of that name."""
    env = {"ACPPOOL_AGENT": name, "PYTHONPATH": str(ROOT.parent)}
    return [{"name": "pool", "command": sys.executable, "args": ["-m", "acppool.mcp", "--store", str(DB)],
             "env": [{"name": k, "value": v} for k, v in env.items()]}]


CONFIG = supervisor.Config.under(STATE, kinds=KINDS, servers=servers, prompt=UPLOADS.prompt)

if __name__ == "__main__":
    supervisor.main(CONFIG)
