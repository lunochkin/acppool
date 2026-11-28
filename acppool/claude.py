"""Claude, through Anthropic's ACP adapter (`@agentclientprotocol/claude-agent-acp`): a message into a running turn,
the app's MCP tools allowed without asking, Claude in Chrome when an agent has it on, and the plan's rate limits."""

from pathlib import Path
from typing import Callable

from acppool.adapters import npm
from acppool.supervisor import Agent, Kind

PACKAGE = "@agentclientprotocol/claude-agent-acp"
STEER = "_session/steering"  # the adapter's extension for a message into a running turn


def meta(agent: Agent, servers: list[dict]) -> dict:
    options = {"allowedTools": [f"mcp__{s['name']}" for s in servers]} | ({"extraArgs": {"chrome": ""}} if agent.chrome else {})
    return {"claudeCode": {"options": options}}


def rate(update: dict) -> tuple[str, dict] | None:
    """The plan's rate limit, as the adapter reports it with a usage update: its window (five-hour, seven-day, ...)."""
    info = (update.get("_meta") or {}).get("_claude/rateLimit")
    return (info["rateLimitType"], info) if info and info.get("rateLimitType") else None


def claude(command: Callable[[], list[str]]) -> Kind:
    """The kind, run by the adapter's command line: the app knows where it installed it."""
    return Kind(command=command, steer=STEER, meta=meta, chrome=True, rate=rate)


def installed(folder: Path, var: str = "ACPPOOL_NODE") -> Kind:
    """The kind, with the adapter npm installed in the folder (a package.json there pins its version)."""
    return claude(npm(folder, PACKAGE, var=var))
