// A worker's states as acppool.pool.status gives them, each its word on a badge, what it says in full and its tone.
import { pool, type State } from "./setup.js";
import type { Worker } from "./types.js";

export const STATES: Record<string, State> = {
  idle: { word: "waiting", says: "waiting for work", tone: "font-medium text-foreground/75 ring-1 ring-border ring-inset" },
  assigned: { word: "picking up", says: "picking up", tone: "bg-primary text-primary-foreground" },
  working: { word: "working", says: "working", tone: "bg-doing text-white" },
  reading: { word: "on your message", says: "working on your message", tone: "bg-doing text-white" },
  asking: { word: "asks you", says: "asks you", tone: "bg-asking text-white" },
  approve: { word: "needs approval", says: "asks your permission for a tool", tone: "bg-asking text-white" },
  answered: { word: "has your answer", says: "has your answer, sent once its turn ends", tone: "bg-warn text-white" },
  replied: { word: "your turn", says: "waits for your reply", tone: "bg-ready text-white" },
  held: { word: "held", says: "held: it gets no new work", tone: "bg-queued text-white" },
  stopped: { word: "stopped", says: "stopped on its job, the job still open", tone: "font-medium text-foreground/75 ring-1 ring-border ring-inset" },
  cleared: { word: "cleared", says: "cleared: its job goes with your next message", tone: "font-medium text-ready ring-1 ring-ready/40 ring-inset" },
  running: { word: "on a run", says: "waits on its run in the background; woken when the run ends", tone: "bg-doing/12 text-doing ring-1 ring-doing/40 ring-inset" },
  starting: { word: "starting", says: "starting", tone: "animate-pulse bg-warn text-white" },
  failed: { word: "failed", says: "failed: its agent does not start", tone: "bg-asking text-white" },
  gone: { word: "gone", says: "gone: its agent is not running", tone: "bg-muted font-medium text-muted-foreground" },
};

export const stateOf = (st: string): State | undefined => pool().states[st] || STATES[st];
// what a state says in full, for a title or a list
export const says = (st: string) => stateOf(st)?.says || st;

export const isFree = (w: Worker) => !w.job && !w.held && w.status === "idle";

// a state as a dot's kind: asking, its turn (waiting for your reply), working, free, or away
export const dotOf = (st: string) => ["asking", "approve"].includes(st) ? "asking" : ["replied", "cleared"].includes(st) ? "turn" : st === "blocked" ? "blocked"
  : ["working", "reading", "assigned", "answered", "held", "starting"].includes(st) ? "working" : ["idle", "stopped"].includes(st) ? "free" : "away";
