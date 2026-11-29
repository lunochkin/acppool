# acppool/ui

React components for a board's workers, taken from the board they were first written for: a worker's state as a
badge or a dot, how full its context is, a turn's steps, a question with lettered options, a permission its agent
asks, a job stopped or cleared, a run it waits on, and the **Give to \<worker\>** button for any piece of the
board's work.

They are TypeScript source with no build of their own and no package to install. A board links `ui/src` into its
own source and builds it with the rest.

## What a board needs

- **React, Vite and Tailwind v4, with shadcn/ui** of either flavour (Radix or Base UI): `button` and `input`
  under `@/components/ui`, `cn` in `@/lib/utils`, `class-variance-authority` and `lucide-react`. The trace and the
  code block a turn's steps are drawn on come with these components (`src/prims`), and so do their menu and folds.
- **[assistant-ui](https://www.assistant-ui.com)** (`npm install @assistant-ui/react`) for a worker's thread: its
  scrolling, running state and composer are assistant-ui's.
- **Its colours** as Tailwind colours: `doing` (working, all is well), `asking` (it needs you), `queued` (it waits),
  `warn` and `warn-ink`, `ready` (your turn) and `blocked` (away).
- **The link**, kept as a link so the files resolve `react` and `@/` from the board:

  ```sh
  ln -s ../../acppool/ui/src ui/acppool     # from the board, to wherever acppool is
  ```

  `resolve.preserveSymlinks: true` in `vite.config.ts`, `"preserveSymlinks": true` in `tsconfig.json`, and
  `@source "./acppool";` in its CSS, so Tailwind sees their classes.

## Setting it up

Once, before anything draws:

```tsx
import { setupPool } from "./acppool/index.js";

setupPool({
  act: (worker, action, arg, msg) => postToMyBoard(worker, action, arg, msg),  // your route to acppool.control
  usePending: (worker, action) => useMyPending(worker, action),               // a hook
  workers: () => myState().pool,                                              // acppool.pool.workers, with each agent as `live`
  md: (text) => <Markdown>{text}</Markdown>,                                  // optional; plain text without
});
```

The `answer` action carries a JSON string with `question_id` and `text`. Pass both to `control.answer` so a stale form cannot answer a replacement question.

`give` (how a piece of work goes to a worker, `act(worker, "give", item)` by default), `upload` and `accept` (a
file attached to a message, and the line the message carries for it), `inline`, `rich`,
`jobTitle`, `hue`, `autoCompact`, `states` (your own states, or the pool's in your words), `runStatus` (what a
worker waiting on a run is asked for its status) and `useHighlight` (a hook that highlights code, shiki say; plain
lines without) are optional.

Then draw them anywhere: `<GiveButton kind="issue" name="#42" />`, `<StateBadge st={w.status} />`,
`<PermissionAsk w={w} />`, `<Steps steps={turn.steps} />`. A board with its own suggestions or its own give menu
passes `candidates` and `onMenu` to `GiveButton`.

A worker's page is its `<WorkerThread>`, over the blocks `acppool.sessions.blocks` makes of its session and the
board's own events: each turn's steps as assistant-ui's message parts, each tool call a row of its own, the board's
events drawn by the board (`renderEvent`), `<NeedsYou w={w} />` at its end (`footer`). Its composer is assistant-ui's:
a draft per worker, files that go up through the setup's `upload` as they are attached, an answer or a message,
Stop and Release; the board adds its own buttons (`tools`) and its own ways to send (`sends`). `takeDraft(worker)`
takes what is typed, for a note that goes with a chosen option. `<NeedRow>` is one worker in a list of what waits on you.
