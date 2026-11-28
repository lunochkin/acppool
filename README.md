# acppool

A pool of coding agents spoken to over the [Agent Client Protocol](https://agentclientprotocol.com), for an app that
gives them work and a human who oversees them. Standard library only.

- `supervisor`: a process that owns the agents' adapter processes, so a turn outlives the app's restart; it resumes
  each session on start, and logs every event to `sessions/<name>.jsonl`. `client` is the app's side of it.
- `claude`: Claude Code's ACP adapter as an agent kind; `installed(folder)` runs it from the app's npm install.
- `adapters`: an adapter installed with npm: Node, and the package's script.
- `codex`: Codex through Zed's ACP adapter (`@zed-industries/codex-acp`), each session set to edit its folder
  (`Kind.options`, ACP's session config options); no message during a turn, so one waits for the turn's end.
- `pool`: the members, their jobs and queues, over a swappable `Store` (SQLite, a JSON file, or memory).
- `push`: each idle agent sent what comes next (an answer, a message, the end of a run it waits on, its next job),
  through an `App` whose hooks say what a job is.
- `control`: the human's controls: give, say, answer, clear, reset, hold, take back, end.
- `needs`: what waits on the human, each with a key to notify it once.
- `mcp`: the agents' MCP server, with the pool's own tools: `ask` the human, `wait` on a run in the background;
  `server` gives it to `Config.servers`.
- `uploads`: files the human attaches to a message, kept by content and sent to the agent as paths and images.
- `sessions`: the event logs cut into sessions, a session folded into its turns, and each turn's tokens and cost.

## Tests

    python3 -m unittest discover -s acppool/tests -t .

They run the supervisor over a miniature ACP agent (`acppool/tests/fake_agent.py`), in a temporary folder.
