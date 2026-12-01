"""Codex, through the ACP adapter `@agentclientprotocol/codex-acp` (built on the Codex App Server; it bundles the Codex
it runs). Each session is set to the `agent` mode, which edits the session's folder and runs commands, whatever Codex's
own config says; a model, when the app names one, is set the same way. Codex reviews its own risky actions ("Guardian
Review"), so it asks the human for fewer permissions than Claude does."""

from pathlib import Path
from typing import Callable

from acppool.adapters import npm
from acppool.claude import STEER
from acppool.supervisor import Kind

PACKAGE = "@agentclientprotocol/codex-acp"
SETTINGS = {"model": "model", "effort": "reasoning_effort"}  # what an agent may choose, as the adapter's config options


def codex(command: Callable[[], list[str]], mode: str = "agent", model: str | None = None) -> Kind:
    """The kind, run by the adapter's command line; `model` one the adapter lists, else Codex's own config decides."""
    return Kind(command=command, steer=STEER, options={"mode": mode, **({"model": model} if model else {})}, compact="/compact",
                settings=SETTINGS)


def installed(folder: Path, var: str = "ACPPOOL_NODE", mode: str = "agent", model: str | None = None) -> Kind:
    """The kind, with the adapter npm installed in the folder (a package.json there pins its version)."""
    return codex(npm(folder, PACKAGE, var=var), mode, model)
