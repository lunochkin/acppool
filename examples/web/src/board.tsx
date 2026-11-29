// The board's side of acppool's components: its state, polled from server.py, and setupPool with its routes, so a
// component's action (give, answer, permit, ...) reaches acppool.control there.
import { useSyncExternalStore, type ReactNode } from "react";
import { setupPool, type Job, type Worker } from "./acppool/index.js";

// a task, and where it stands: open, queued or worked on by a worker now, done by the one it was last given to, or taken back
export interface Task { id: string; title: string; notes: string; at: string; state: "open" | "queued" | "working" | "done" | "back"; by?: string; since?: string }
export interface State { tasks: Task[]; workers: Worker[] }

// the state everything draws from: read every 2 s, and at once after an action
let state: State = { tasks: [], workers: [] };
const subs = new Set<() => void>();
const changed = () => subs.forEach((f) => f());
let inFlight: Promise<void> | undefined;
let revision = 0;
let readers = 0;
let timer: ReturnType<typeof setInterval>;

async function refresh() {
  let started: number;
  do {
    started = revision;
    try {
      const r = await fetch("/api/state");
      if (r.ok) {
        const next: State = await r.json();
        if (started === revision) { state = next; changed(); }
      }
    } catch (error) {
      if (started === revision) throw error;
    }
  } while (started !== revision);
}

function poll() {
  return inFlight ??= refresh().finally(() => { inFlight = undefined; });
}

// A mutation supersedes an earlier read. Multiple mutations during that read need only one fresh request.
export function load() {
  revision++;
  return poll();
}

function subscribeBoard(listener: () => void) {
  subs.add(listener);
  if (++readers === 1) {
    const tick = () => { void poll().catch(() => {}); }; // a failed poll is retried on the next tick
    timer = setInterval(tick, 2000);
    tick();
  }
  return () => {
    subs.delete(listener);
    if (--readers === 0) clearInterval(timer);
  };
}

export function useBoard(): State {
  return useSyncExternalStore(subscribeBoard, () => state);
}

export async function post<T = Record<string, unknown>>(path: string, body: unknown): Promise<T & { error?: string }> {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return r.json().catch(() => ({ error: `HTTP ${r.status}` }));
}

// a line under the header: what an action did, or why it did not
let said = "";
export const say = (text: string) => { said = text; changed(); setTimeout(() => { if (said === text) { said = ""; changed(); } }, 4000); };
export const useSaid = () => useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, () => said);

// the actions under way, by worker and action, so their buttons say so
let busy: Record<string, number> = {};
const mark = (key: string, by: number) => { busy = { ...busy, [key]: (busy[key] || 0) + by }; changed(); };

async function act(worker: string, action: string, arg = "", msg?: string): Promise<boolean> {
  mark(`${worker}|${action}`, 1);
  try {
    const r = await post("/api/act", { worker, action, arg });
    say(r.error || msg || `${worker}: ${action}`);
    await load();
    return !r.error;
  } finally { mark(`${worker}|${action}`, -1); }
}

// an agent's text, lightly: paragraphs, **bold** and `code`; enough for a demo, a real board brings its own markdown
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) =>
    part.startsWith("**") ? <b key={i}>{part.slice(2, -2)}</b> : part.startsWith("`") ? <code key={i} className="rounded bg-muted px-1 font-mono text-[0.9em]">{part.slice(1, -1)}</code> : part);
}
const Md = ({ text }: { text: string }) => <div className="grid gap-2">{text.trim().split(/\n\s*\n/).map((para, i) => <p key={i} className="whitespace-pre-wrap">{inline(para)}</p>)}</div>;

const title = (j: Job) => state.tasks.find((t) => t.id === j.name)?.title || j.name;

setupPool({
  act,
  usePending: (worker, action) => useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, () => (busy[`${worker}|${action}`] || 0) > 0),
  workers: () => state.workers,
  jobTitle: title,
  md: (t) => <Md text={t} />,
  inline: (t) => <>{inline(t)}</>,
  // a file attached to a message: kept by the board, its link in the message sends it to the agent as an image
  upload: async (file) => {
    const data = await new Promise<string>((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result)); r.onerror = no; r.readAsDataURL(file); });
    const r = await post<{ link: string }>("/api/upload", { data, name: file.name, type: file.type });
    if (r.error) throw new Error(r.error);
    return r.link;
  },
  autoCompact: () => 0,
});
