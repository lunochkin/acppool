"""Claude, through Anthropic's ACP adapter (`@agentclientprotocol/claude-agent-acp`): a message into a running turn,
the app's MCP tools allowed without asking, Claude in Chrome when an agent has it on, and the plan's rate limits."""

from pathlib import Path
from typing import Callable

from acppool.adapters import npm
from acppool.supervisor import Agent, Kind

PACKAGE = "@agentclientprotocol/claude-agent-acp"
STEER = "_session/steering"  # the adapter's extension for a message into a running turn
SETTINGS = {"model": "model", "effort": "effort"}  # what an agent may choose, as the adapter's config options
# The label Claude Code reports its requests under. The SDK's default, sdk-ts, uses up a plan's limits faster for the
# same tokens (anthropics/claude-code#97074); the SDK keeps a value already set.
ENTRYPOINT = "acppool"


def meta(agent: Agent, servers: list[dict], extra: dict | None = None) -> dict:
    """The session's Agent SDK options: the app's MCP tools allowed, Chrome when on, and the kind's own `extra`
    (its allowedTools added to the MCP tools; settingSources, say, to leave the user's own settings out)."""
    extra = dict(extra or {})
    tools = [f"mcp__{s['name']}" for s in servers] + list(extra.pop("allowedTools", []))
    options = {"allowedTools": tools} | ({"extraArgs": {"chrome": ""}} if agent.chrome else {}) | extra
    return {"claudeCode": {"options": options}}


def rate(update: dict) -> tuple[str, dict] | None:
    """The plan's rate limit, as the adapter reports it with a usage update: its window (five-hour, seven-day, ...)."""
    info = (update.get("_meta") or {}).get("_claude/rateLimit")
    return (info["rateLimitType"], info) if info and info.get("rateLimitType") else None


def claude(command: Callable[[], list[str]], options: dict | None = None, entrypoint: str | None = ENTRYPOINT) -> Kind:
    """The kind, run by the adapter's command line: the app knows where it installed it. `options` are Agent SDK
    options for every session; `entrypoint` the label its requests carry (none: the SDK's own)."""
    return Kind(command=command, steer=STEER, meta=lambda agent, servers: meta(agent, servers, options), chrome=True, rate=rate,
                compact="/compact", settings=SETTINGS, env={"CLAUDE_CODE_ENTRYPOINT": entrypoint} if entrypoint else {})


def installed(folder: Path, var: str = "ACPPOOL_NODE", options: dict | None = None,
              entrypoint: str | None = ENTRYPOINT) -> Kind:
    """The kind, with the adapter npm installed in the folder (a package.json there pins its version)."""
    return claude(npm(folder, PACKAGE, var=var), options, entrypoint)
