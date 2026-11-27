"""Claude, through Anthropic's ACP adapter (`@agentclientprotocol/claude-agent-acp`): a message into a running turn,
the app's MCP tools allowed without asking, and Claude in Chrome when an agent has it on."""

from typing import Callable

from acppool.supervisor import Agent, Kind

STEER = "_session/steering"  # the adapter's extension for a message into a running turn


def meta(agent: Agent, servers: list[dict]) -> dict:
    options = {"allowedTools": [f"mcp__{s['name']}" for s in servers]} | ({"extraArgs": {"chrome": ""}} if agent.chrome else {})
    return {"claudeCode": {"options": options}}


def claude(command: Callable[[], list[str]]) -> Kind:
    """The kind, run by the adapter's command line: the app knows where it installed it."""
    return Kind(command=command, steer=STEER, meta=meta, chrome=True)
