// A worker's small pieces, wherever a board shows one: its state as a badge or a dot, how full its context is, and
// what waits on you: a permission its agent asks, its job stopped or cleared, a run it waits on, an agent gone.
import { useContext } from "react";
import { pool, usePending } from "./setup.js";
import { InlinePermission } from "./inline.js";
import { dotOf, isFree, says, stateOf } from "./states.js";
import { ago, stamp } from "./time.js";
import { Callout, SmallButton, Warn } from "./kit.js";
import type { Worker } from "./types.js";
import { cn } from "@/lib/utils";

export const home = (p: string) => p.replace(/^\/Users\/[^/]+/, "~");
export const For = ({ at }: { at: string }) => <span className="cursor-help" title={`since ${stamp(at)}`}>{ago(at) === "now" ? "just now" : `for ${ago(at)}`}</span>;

// a worker's state at a glance: one colour each, the working one pulsing
export function StateBadge({ st, small }: { st?: string; small?: boolean }) {
  if (!st) return null;
  const s = stateOf(st);
  return <span title={says(st)} className={cn("inline-flex items-center gap-1.5 rounded-full font-semibold whitespace-nowrap", small ? "px-1.5 text-2xs" : "px-2 py-px text-xs", s?.tone || "bg-muted text-muted-foreground")}>
    {st === "working" && <i className="size-1.5 animate-pulse rounded-full bg-white/70" />}{s?.word || st}</span>;
}

// a worker's state as a dot: asking, its turn ended waiting for your reply, working, free or away, ringed in its own colour.
// Working is an open arc, not a dot, so it reads by its shape as well as its colour, and turns where motion is allowed
const DOT: Record<string, string> = { asking: "bg-asking animate-pulse", blocked: "bg-asking", working: "size-2.5 border-2 border-doing border-t-transparent motion-safe:animate-spin",
  turn: "bg-ready", free: "bg-warn", away: "bg-blocked" };
export const StateDot = ({ name, st, title }: { name: string; st: string; title?: string }) => <span title={title} className={cn("size-2 shrink-0 rounded-full ring-2 ring-offset-1 ring-offset-background", DOT[dotOf(st)])}
  style={{ ["--tw-ring-color" as string]: `hsl(${pool().hue(name)} 55% 55%)` }} />;

// how full the worker's context is, and whether it is to be compacted
const ktok = (n: number) => n >= 1e6 ? `${(n / 1e6).toFixed(n % 1e6 ? 1 : 0)}M` : `${Math.round(n / 1000)}k`;
export function CtxBar({ w, withButton, compact }: { w: Worker; withButton?: boolean; compact?: boolean }) {
  const p = pool(), compacting = usePending(w.name, "compact");
  const c = w.context;
  if (!c || c.used == null) return null;
  const auto = p.autoCompact(), level = c.pct >= 80 ? "high" : c.pct >= 50 ? "mid" : "low";
  const btn = withButton && w.live && w.status !== "gone"
    ? (w.compactDue ? <span className="text-warn-ink">compacts after its current job</span>
      : <SmallButton title={isFree(w) || ["idle", "stopped", "quiet"].includes(w.status) ? "Compact now: it is between jobs" : "Compact once its current job is done"}
        disabled={compacting} onClick={() => p.act(w.name, "compact", "", `${w.name}: compaction asked for`)}>{isFree(w) ? "Compact now" : "Compact after this job"}</SmallButton>)
    : w.compactDue ? <span className="text-warn-ink">compacts next</span> : null;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground" title={`Its context: ${c.used.toLocaleString()} of ${c.window.toLocaleString()} tokens${auto ? `; compacted between jobs past ${auto}%` : ""}${w.live?.usage?.cost ? `; its session has cost $${w.live.usage.cost.amount.toFixed(2)}` : ""}`}>
      {!compact && <span>context</span>}<span className={cn("relative h-1.5 rounded-full bg-muted", compact ? "w-12" : "max-w-40 min-w-16 flex-1")}>
        <i className={cn("absolute inset-y-0 left-0 rounded-full", level === "high" ? "bg-asking" : level === "mid" ? "bg-warn" : "bg-doing")} style={{ width: `${Math.min(100, c.pct)}%` }} />
        {auto > 0 && <b className="absolute -inset-y-1 w-px bg-foreground/50" style={{ left: `${auto}%` }} />}</span>
      <span className="tabular-nums">{compact ? `${c.pct}%` : `${ktok(c.used)} / ${ktok(c.window)}, ${c.pct}%`}</span>{btn}</div>
  );
}

// a permission its agent asks before a tool runs: the choices its agent offers, one click each
export function PermissionAsk({ w }: { w: Worker }) {
  const p = pool(), busy = usePending(w.name, "permit"), perm = w.live?.permission, inline = useContext(InlinePermission);
  if (!perm || (perm.call && perm.call === inline)) return null;  // on its call's row in the thread already
  return <Callout tone="asking" className="grid gap-1.5 px-3 py-2 text-xs"><Warn strong>{w.name} asks your permission</Warn>
    <code className="line-clamp-3 font-mono text-xs whitespace-pre-wrap text-foreground/80">{perm.tool || "a tool"}</code>
    <span className="flex flex-wrap gap-1.5">{perm.options.map((o) => <SmallButton key={o.id} disabled={busy} variant={o.kind?.startsWith("reject") ? "outline" : "default"}
      onClick={(e) => { e.stopPropagation(); void p.act(w.name, "permit", o.id, `${w.name}: ${o.name || o.id}`); }}>{o.name || o.id}</SmallButton>)}</span></Callout>;
}

// a worker stopped on its job, the job still open: carry on, or take the job back, left open for later
export function Stopped({ w }: { w: Worker }) {
  const p = pool(), going = usePending(w.name, "continue"), giving = usePending(w.name, "takeback"), busy = going || giving, job = w.job?.name || "its job";
  if (w.status !== "stopped") return null;
  return <Callout tone="queued" className="grid gap-1.5 px-3 py-2 text-xs"><span className="text-foreground/80">{w.live?.turn?.error || "Its turn ended with its task still open: it waits for you."}</span>
    <span className="flex flex-wrap gap-1.5"><SmallButton disabled={busy} onClick={(e) => { e.stopPropagation(); void p.act(w.name, "continue", "", `${w.name} carries on`); }}>Continue</SmallButton>
      <SmallButton variant="outline" disabled={busy} title={`${job} goes back to open, held by nobody, for you to give later; ${w.name} is free for its next job`}
        onClick={(e) => { e.stopPropagation(); void p.act(w.name, "takeback", "", `${job} taken back from ${w.name}`); }}>Take the job back</SmallButton></span></Callout>;
}

// after a clear: its job waits for your next message, or goes now
export function Cleared({ w }: { w: Worker }) {
  const p = pool(), busy = usePending(w.name, "continue");
  if (w.status !== "cleared" || !w.job) return null;
  return <Callout tone="queued" className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2 text-xs"><span className="text-foreground/80">Its context was cleared. Its job, <b>{p.inline(p.jobTitle(w.job))}</b>, goes with your next message.</span>
    <SmallButton variant="outline" disabled={busy} onClick={() => void p.act(w.name, "continue", "", `${w.name} has its job again`)}>Send it the job now</SmallButton></Callout>;
}

// what a worker on a run is asked for its status: woken, it answers with a note (a tool call, so it is not left in a
// thought), then waits again
const STATUS = "Where does your run stand? Without stopping it, answer with `note` on your task, in full: what is done, what runs now and what is left, with the time you expect each part to finish and the whole run to end. Then call `wait` again on the same process and end your turn.";

// a worker waiting on a run in the background: woken when the process ends, or now on Check now
export function Running({ w }: { w: Worker }) {
  const p = pool(), busy = usePending(w.name, "continue"), r = w.waiting;
  if (!["running", "replied"].includes(w.status) || !r) return null;  // a reply to you while its run goes on shows the run too
  return <Callout tone="ok" className="grid gap-1.5 px-3 py-2 text-xs"><span className="text-foreground/80">It waits on its run, <For at={r.at} />: <b>{p.inline(r.what)}</b>.
    The board wakes it when process <code>{r.pid}</code> ends{r.output ? <>, with the end of <code>{home(r.output)}</code></> : null}.</span>
    <span className="flex flex-wrap gap-1.5"><SmallButton variant="outline" disabled={busy} title="Wake it now to look at the run; it waits again if the run still goes"
      onClick={(e) => { e.stopPropagation(); void p.act(w.name, "continue", "", `${w.name} checks its run now`); }}>Check now</SmallButton>
      <SmallButton variant="outline" disabled={busy} title="Ask it where the run stands and when it should finish; it waits again after"
        onClick={(e) => { e.stopPropagation(); void p.act(w.name, "continue", STATUS, `${w.name} reports its run's status`); }}>Status and time left</SmallButton></span></Callout>;
}

// what its agent last said about itself, when it does not run
export const Down = ({ w }: { w: Worker }) => w.status === "failed" || w.status === "gone"
  ? <Warn as="p" className="text-ui">{w.status === "failed" ? `Its agent failed: ${w.live?.error || "it does not start"}.` : "Its agent is not running."}{w.job ? " Its job is unfinished: give it to another worker." : ""} Remove it from the pool.</Warn> : null;
