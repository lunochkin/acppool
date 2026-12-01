"""Grok, through its own CLI (`grok agent --no-leader stdio`): it speaks ACP, so no adapter is involved. A CLI that is
signed in, or `XAI_API_KEY` in the environment, is enough; the supervisor does not sign in. A message into a running
turn is an interjection. One that arrives as the turn ends, Grok runs as a turn of its own. Tool calls are asked of
the app, unless `yolo`."""

import os
import shutil
from pathlib import Path
from typing import Callable

from acppool.supervisor import Kind

STEER = "_x.ai/interject"  # a message into the running turn; it answers {"status": "queued"}
SETTINGS = {"model": "model", "effort": "reasoning_effort"}  # what an agent may choose, as Grok's config options


def exe(var: str = "ACPPOOL_GROK") -> str | None:
    """The grok CLI: the variable's, else the PATH's, else the installer's usual places."""
    if os.environ.get(var):
        return os.environ[var]
    return shutil.which("grok") or next(
        (p for p in (str(Path.home() / ".local" / "bin" / "grok"), str(Path.home() / ".grok" / "bin" / "grok")) if Path(p).exists()), None)


def argv(found: str | None, var: str = "ACPPOOL_GROK") -> list[str]:
    """Its command line. `--no-leader` keeps the agent in this process, which the supervisor owns."""
    if not found:
        raise RuntimeError(f"no grok: install the Grok CLI, or set {var}")
    return [found, "agent", "--no-leader", "stdio"]


def message(session: str | None, blocks: list[dict]) -> dict:
    """An interjection: the text, and the blocks, so an image in the message goes with it."""
    text = "\n".join(b["text"] for b in blocks if b.get("type") == "text" and b.get("text"))
    return {"sessionId": session, "text": text, "content": blocks}


def grok(command: Callable[[], list[str]] | None = None, model: str | None = None, yolo: bool = False,
         var: str = "ACPPOOL_GROK") -> Kind:
    """The kind. `model` one Grok lists, else Grok's own default. `yolo` approves its tool calls."""
    def launch() -> list[str]:
        return command() if command else argv(exe(var), var)
    return Kind(command=launch, steer=STEER, steer_params=message, options={"model": model} if model else {},
                meta=(lambda agent, servers: {"yoloMode": True}) if yolo else None, compact="/compact", settings=SETTINGS)
