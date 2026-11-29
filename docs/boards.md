# Building a board with acppool

Start with the two processes in the [README integration example](../README.md#integrate-with-your-app). The supervisor owns the adapter processes and writes their events. Your application owns the meaning of a job, its queue, and what counts as completion.

## Customize a job

Subclass `push.App` when a job needs more than its name as a prompt. For example, the web board’s `brief` looks up the task by ID and adds the note the user sent with it. [Example Board class](../examples/web/server.py)

| Hook | When to use it |
| --- | --- |
| `brief`, `preamble` | Build instructions for one job or add standing instructions for a worker. |
| `judge` | Take, keep, or drop a queued item when its turn comes. |
| `job_over` | Keep an item assigned across turns until your app records it as complete. |
| `run_of`, `resumable` | Share a session between related jobs or find a previous session for a job. |
| `interrupted`, `finish_on_error` | Decide how to recover an interrupted turn or which adapter errors count as completion. |
| `record` | Send assignments, answers, and other actions to your own activity log. |

An adapter error or a cancelled turn leaves the default job open. A person can continue it, end it, or take it back. [App hooks and delivery loop](../acppool/push.py) · [Worker controls](../acppool/control.py)

## Connect storage and a frontend

- Use `pool.SqliteStore`, `pool.JsonStore`, `pool.MemoryStore`, or implement the `Store` protocol over your existing database. Pool timestamps include the local offset. Use `sessions.local` to compare them with local board events. [Pool and stores](../acppool/pool.py)
- Read worker state with `pool.workers` and build a thread with `sessions.blocks`. Session event logs also supply turns, token counts, and cost when an adapter reports them. [Session logs](../acppool/sessions.py) · [Usage limits](../acppool/limits.py)
- Expose your own routes for worker actions. On `main`, pass the displayed question ID to `control.answer` (the `at` timestamp for older questions). For permissions, pass the option ID from the displayed request to `control.permit`. [Example routes](../examples/web/server.py) · [React setup and components](../ui/README.md)
- Register the pool’s `ask` and `wait` MCP tools alongside your application’s tools. Use `needs` to identify questions, permission requests, and replies that need someone’s attention. [MCP server](../acppool/mcp.py) · [Notifications](../acppool/needs.py)

## Demo recordings

The browser recording uses a scripted demo agent. The terminal recording uses Claude Code and shows a job finishing while the board is closed. Each recording script lists its prerequisites and how to reproduce it. [Browser recording script](board.record.js) · [Terminal recording](demo.gif) · [VHS script](demo.tape)
