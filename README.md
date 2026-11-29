# acppool

Give your board's work to coding agents, and stay in the loop. acppool runs a pool of agents (Claude Code, Codex,
Goose or any other [ACP](https://agentclientprotocol.com) agent) for an app that already holds work: tasks, issues,
tickets, reviews. Your app decides what a job is; acppool runs the agents, queues their work, holds their questions
and permission requests until a person answers, and keeps every turn going when your app restarts.

![A task is given to a worker with one click; the worker reads, writes hello.py, asks permission to run it, is allowed, and the task is done](https://raw.githubusercontent.com/lunochkin/acppool/main/docs/board.gif)

It comes in two halves:

- **A Python library** for your back end: standard library only, nothing to install beside it. A supervisor process
  owns the agents; your app gives them work and answers them with a few function calls.
- **React components** for your page ([`ui/`](ui)): a **Give to \<worker\>** button for any item on your board, each
  worker's state and context, what waits on you, and the worker's thread and composer, on
  [assistant-ui](https://www.assistant-ui.com).

## Why

There are SDKs that talk to one agent, and finished apps that manage many of them. acppool is the layer in between:
the part every agent board builds for itself.

- **Turns outlive your app.** The supervisor runs apart from your app. Restart or redeploy the board, and running
  turns carry on; restart the supervisor, and each agent takes up its session again.
- **A human stays in the loop.** An agent can `ask` you (an MCP tool acppool gives it), and a permission request
  waits until someone answers it. Nothing is decided for you by a timeout or a default policy.
- **It fits your app, not the other way round.** No web server and no database of its own: you call functions, read
  files, keep the pool in your own store, and draw the components in your own page.

## Try it

```sh
git clone https://github.com/lunochkin/acppool && cd acppool
python3 examples/board.py
```

```
> join fake /tmp ada            # a miniature agent that echoes; needs nothing installed
> give ada hello
ada > tool: Read a
ada · echo:hello
ada ends its turn
```

The same board in the browser, on acppool's components (Node.js needed to build the page):

```sh
(cd examples/web && npm install && npm run build)
python3 examples/web/server.py            # http://localhost:8791
```

Write a task, give it to a worker with its button, and follow the worker's thread: its steps, its questions and the
permissions it asks wait for you there.

To run Claude instead of the fake agent, install its ACP adapter once and have Claude Code signed in, then start a
`claude` worker on either board:

```sh
(cd examples/acp && npm install)
python3 examples/board.py
> join claude /tmp/demo ada
> give ada Write hello.py that greets me. Use the ask tool to ask me which language I want.
```

Leave the board while ada works, start it again, and ada's turn is still running or done:

![A Claude worker asks a question, gets an answer, and finishes its turn while the board is closed](https://raw.githubusercontent.com/lunochkin/acppool/main/docs/demo.gif)

The two recordings are made again from [`docs/board.record.js`](docs/board.record.js) (the web board with a scripted
demo agent, `examples/demo_agent.py`) and [`docs/demo.tape`](docs/demo.tape) (the terminal board, with
[VHS](https://github.com/charmbracelet/vhs)).

## Install

```sh
pip install acppool                        # Python 3.10 or newer, macOS or Linux
```

Each agent brings its own runtime: Claude's and Codex's ACP adapters are npm packages (Node.js), and agents that
speak ACP themselves, like Goose, need nothing more. The React components are source, not a package: link `ui/src`
into your page; [`ui/README.md`](ui/README.md) says what it needs.

## How it fits together

```
your page ──your routes──▶ your app ──socket + files──▶ supervisor ──ACP──▶ adapter ──▶ the agent
 (ui/: Give, threads)        │                             │                              │
                             └─ pool, push, control        └─ one event log per agent     └─ MCP: ask, wait
```

- **`supervisor`** runs as its own process and owns one adapter process per agent. It starts, prompts, steers,
  cancels and resumes sessions, holds permission requests, and writes every event to `sessions/<name>.jsonl`. Your
  app commands it over a Unix socket (`client`) and reads its state from files, so a reader never waits on it.
  Its socket, its files and its logs are readable by its user alone.
- **`pool`** is your record of the workers: each one's job, queue, question and messages not yet delivered, kept in
  a `Store` (SQLite, a JSON file, memory, or your own database). Its records are stamped in local time with the
  offset (`pool.stamp`); to compare one with your own events in local time, read it with `sessions.local`.
- **`push`** decides what an idle worker gets next: an answer, a message, the end of a run it waits on, a compaction
  when its context is full, or its next job. Your `App` subclass says what a job is. Each of these is sent with an ID
  the supervisor takes once, so one sent again after a crash is not run twice; and a worker whose agent is slow to
  answer holds only itself (`with push.LOCK:` holds them all, for an app that must know no job starts meanwhile).
- **`control`** has your controls: give, move, say, answer, permit, clear, reset, hold, drop, take back, end.
  Adapter errors keep a job open for retry or explicit completion. Override `App.finish_on_error` to accept specific failures.
  A turn you cancel keeps its job open too: carry it on, take it back or end it.
  For `control.answer(app, worker, text, question_id)`, pass the ID from the displayed question (its `at` timestamp for older records).
  For `control.permit(app, worker, option)`, pass the option ID from the permission shown to the person. Each request has its own IDs, even when adapters reuse the same choices.
- **`needs`** lists what waits on you (a question, a permission, a reply), each with a key to notify it once.
- **`mcp`** is the agents' MCP server with the pool's own tools: `ask` you, and `wait` on a background run. Your
  app's tools go beside them in the same server.
- **`sessions`** reads the event logs: a worker's sessions and turns with their tokens and cost, a session merged
  with your board's events for its thread (`blocks`), and the stretches of sessions a job was worked in.
- **`limits`** reads the plans' usage limits (the share of each window used, when it resets) wherever agents report
  them, and forecasts each window to its reset.

## Writing a board

The back end is three pieces: the supervisor's configuration, an `App`, and a loop that runs the push.

```python
from acppool import claude, control, pool, push, supervisor

# agentd.py, run as its own process; servers() gives each session your MCP server (acppool's ask and wait in it)
config = supervisor.Config.under(STATE, kinds={"claude": claude.installed(ADAPTER_FOLDER)}, servers=servers)
supervisor.main(config)

# your app
class Board(push.App):
    home = "the board"

    def brief(self, item, worker):          # the prompt a job is sent with
        return f"Fix {item['name']}. Report with the done tool."

    def job_over(self, job, worker):        # a job ends when the agent says so, not when a turn ends
        return job.get("done", False)

app = Board(pool.SqliteStore(STATE / "pool.db"), my_supervisor)  # my_supervisor: call() and agents(), over client
threading.Thread(target=push.run, args=(lambda: app,), daemon=True).start()
control.give(app, "ada", {"kind": "issue", "name": "#42"})
```

Every `App` hook has a default, so the simplest app overrides nothing: a job is one turn, and its brief is its
name. The hooks you are likely to want are `brief`, `job_over`, `judge` (take, keep or drop a queued item when its
turn comes), `run_of` (jobs of one run share a session), `preamble` (standing instructions) and `record` (your
activity log).

The page sets the components up once, with how an action reaches your back end, and draws them where your work is:

```tsx
import { setupPool, GiveButton, WorkerThread, NeedsYou } from "./acppool/index.js";

setupPool({
  act: (worker, action, arg, msg) => post("/api/act", { worker, action, arg }),  // your route to acppool.control
  usePending: (worker, action) => useMyPending(worker, action),
  workers: () => myState().workers,                                            // pool.workers, as your route serves it
});

<GiveButton kind="issue" name="#42" />                                         // on any item of your board
<WorkerThread name={w.name} w={w} blocks={blocks} renderEvent={myEventCard} footer={<NeedsYou w={w} />} />
```

[`examples/web`](examples/web) is a complete board on both halves: a server of about 280 lines on the standard
library, and a page of about 300 more.

## Agents

| Kind | Adapter | Steering mid-turn | After a restart | Notes |
| --- | --- | --- | --- | --- |
| `claude` | [claude-agent-acp](https://github.com/agentclientprotocol/claude-agent-acp) (npm) | yes | resumed | Agent SDK options per kind, e.g. `settingSources` |
| `codex` | [codex-acp](https://github.com/agentclientprotocol/codex-acp) (npm) | yes | resumed | sessions set to the `agent` mode |
| any ACP agent | its own, e.g. `goose acp` | if it offers it | resumed, or loaded | `Kind(command=..., options=...)` |

A `Kind` is the adapter's command line plus what it offers beyond ACP: a steering method, session options (ACP
config options set on every session), Claude-style `_meta`, a rate-limit report, the prompt that compacts its context
(`/compact` for Claude and Codex; a kind without one is never compacted). An agent that cannot resume a
session but can load one is loaded, with the history it replays kept out of the log.

## Status

0.x: in daily use by two boards, and the API may still change between minor versions. Python 3.10 or newer, on
macOS and Linux.

acppool builds on other projects: the ACP adapters above translate each agent to ACP, and
[assistant-ui](https://github.com/assistant-ui/assistant-ui) draws the worker's thread. Its nearest neighbour,
[acpx](https://github.com/openclaw/acpx), is a scriptable ACP client for running one agent from a script or CI, with
permissions decided by policy; acppool is the pool between the agents and your board.

## Tests

```sh
python3 -m unittest discover -s acppool/tests -t .
```

They run the supervisor over a miniature ACP agent ([`acppool/tests/fake_agent.py`](acppool/tests/fake_agent.py))
in a temporary folder, with no network and no agent installed. CI runs them on every Python from 3.10, on Linux and
macOS, with a lint (`ruff check`), a type check (`mypy`) and the example page's typecheck and build.

## License

MIT
