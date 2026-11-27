# acppool

A pool of coding agents spoken to over the [Agent Client Protocol](https://agentclientprotocol.com), for an app that
gives them work and a human who oversees them. Standard library only.

- `supervisor`: a process that owns the agents' adapter processes, so a turn outlives the app's restart; it resumes
  each session on start, and logs every event to `sessions/<name>.jsonl`. `client` is the app's side of it.
- `claude`: Claude Code's ACP adapter as an agent kind.
- `pool`: the members, their jobs and queues, over a swappable `Store` (SQLite or memory).
- `push`: each idle agent sent what comes next (an answer, a message, the end of a run it waits on, its next job),
  through an `App` whose hooks say what a job is.
- `control`: the human's controls: give, say, answer, clear, reset, hold, take back, end.
- `needs`: what waits on the human, each with a key to notify it once.
- `mcp`: the agents' MCP server, with the pool's own tools: `ask` the human, `wait` on a run in the background.
- `sessions`: the event logs cut into sessions, and a session folded into its turns.

## Tests

    python3 -m unittest discover -s acppool/tests -t .

They run the supervisor over a miniature ACP agent (`acppool/tests/fake_agent.py`), in a temporary folder.
