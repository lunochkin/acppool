// The pool as a board's server sends it: acppool's records (pool.workers, the supervisor's agents, client.steps), the
// fields these components read. A board's own Worker extends this one with what it adds.

// a piece of work given to a worker, or waiting in its queue
export interface Job { kind: string; name: string; at: string; brief?: string; note?: string; run?: string; taken?: string; mode?: string }
// one of several questions asked together
export interface QPart { text: string; options: string[]; recommend: string | null }
export interface Question { id?: string; text: string; at: string; answer: string | null; options: string[]; recommend: string | null; parts?: QPart[] }
// a permission the agent asks before a tool runs, and the choices its agent offers
export interface Permission { id?: string; call?: string | null; tool: string | null; options: { id: string; name: string | null; kind: string | null }[] }  // call: the tool call it asks about
// the agent as its supervisor keeps it: null once it is not running
export interface Live {
  agent: string; cwd: string; session: string | null; state: "starting" | "idle" | "busy" | "asking" | "crashed" | "failed" | string;
  compact?: string | null;  // what compacts its context; null: its agent has no way to
  turn?: { began?: string | null; stop?: string | null; error?: string }; since: string; error: string | null; usage?: { used?: number; size?: number; cost?: { amount: number; currency: string } }; permission: Permission | null;
}
export interface Worker {
  name: string; cwd: string; agent: string; status: string; live: Live | null;
  job: Job | null; queue: Job[]; inbox: { id?: string; text: string; at: string }[]; question: Question | null;
  context?: { used: number; window: number; pct: number };
  held?: boolean; compactDue?: boolean;
  waiting?: { pid: number; what: string; output?: string; at: string };
}
// one step of a turn, as acppool.sessions.fold gives it
export interface Step {
  id?: string;  // a tool call's
  at: string; kind: "say" | "thought" | "tool" | "plan" | "user" | "sys" | string; text: string;
  name?: string; title?: string; input?: unknown; status?: "running" | "completed" | "failed" | string; output?: string;
  diffs?: { path: string | null; old: string; new: string }[]; entries?: { content: string; status?: string; priority?: string }[];
}
