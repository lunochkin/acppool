"""Codex, through Zed's ACP adapter (`@zed-industries/codex-acp`): each session switched to the approval preset that lets
it edit its folder and run commands (`auto`; the adapter starts in `read-only`), and to a model when the app names one.
It takes no message during a turn: a message waits for the turn's end."""

import platform
from pathlib import Path
from typing import Callable

from acppool.supervisor import Kind

PACKAGE = "@zed-industries/codex-acp"
PLATFORMS = {("Darwin", "arm64"): "darwin-arm64", ("Darwin", "x86_64"): "darwin-x64",
             ("Linux", "aarch64"): "linux-arm64", ("Linux", "x86_64"): "linux-x64"}


def codex(command: Callable[[], list[str]], mode: str = "auto", model: str | None = None) -> Kind:
    """The kind, run by the adapter's command line; `model` one the adapter lists, else Codex's own config decides."""
    return Kind(command=command, options={"mode": mode, **({"model": model} if model else {})})


def binary(folder: Path) -> Callable[[], list[str]]:
    """The adapter's native binary from the npm install in the folder, run without the package's Node wrapper: stopping
    the wrapper would leave the binary running."""
    def command() -> list[str]:
        p = PLATFORMS.get((platform.system(), platform.machine()))
        if not p:
            raise RuntimeError(f"codex-acp has no build for {platform.system()} {platform.machine()}")
        exe = Path(folder) / "node_modules" / f"{PACKAGE}-{p}" / "bin" / "codex-acp"
        if not exe.exists():
            raise RuntimeError(f"no {PACKAGE}: run npm install in {folder}")
        return [str(exe)]
    return command


def installed(folder: Path, mode: str = "auto", model: str | None = None) -> Kind:
    """The kind, with the adapter npm installed in the folder (a package.json there pins its version)."""
    return codex(binary(folder), mode, model)
