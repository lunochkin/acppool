"""An agent's ACP adapter installed with npm in a folder of the app's: Node to run it, and the package's script."""

import os
import shutil
from pathlib import Path
from typing import Callable


def node(var: str = "ACPPOOL_NODE") -> str | None:
    """Node: the variable's, else the newest nvm install, else the PATH's or Homebrew's."""
    if os.environ.get(var):
        return os.environ[var]
    nvm = sorted((Path.home() / ".nvm" / "versions" / "node").glob("v*/bin/node"),
                 key=lambda p: [int(x) for x in p.parts[-3][1:].split(".") if x.isdigit()])
    return str(nvm[-1]) if nvm else shutil.which("node") or next(
        (p for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node") if Path(p).exists()), None)


def npm(folder: Path, package: str, script: str = "dist/index.js", var: str = "ACPPOOL_NODE") -> Callable[[], list[str]]:
    """The adapter's command line, found when the supervisor starts an agent: an install can come after the app."""
    def command() -> list[str]:
        js, exe = Path(folder) / "node_modules" / package / script, node(var)
        if not exe or not js.exists():
            raise RuntimeError(f"no {package}: {'no node found' if not exe else 'run npm install in ' + str(folder)}")
        return [exe, str(js)]
    return command
