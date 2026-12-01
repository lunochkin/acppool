// acppool's example board: the work you write, grouped by where it stands, each task given to a worker with one
// button; the crew of workers along the top; and the thread of the one you open. Everything about a worker is
// acppool's components; the board draws only its own work and events.
import { useEffect, useState, type FormEvent } from "react";
import { Plus, Trash2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { CtxBar, GiveButton, NeedRow, NeedsYou, StateBadge, StateDot, WorkerThread, ago, anyWorker, home, pool, says, stateOf, waits, type Block, type BoardEvent, type JobBlock, type Worker } from "./acppool/index.js";
import { load, post, say, useBoard, useSaid, type Task } from "./board.js";

const clock = (at?: string) => at ? new Date(at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : "";

// ---------- the board's events in a thread, its tasks by their titles ----------

const VERB: Record<string, string> = { assign: "was given", queue: "had queued", message: "was told", answer: "was answered", permit: "was allowed",
  drop: "had dropped", takeback: "was taken off", hold: "was held", release: "was let go on", join: "joined in", leave: "left", interrupt: "was stopped",
  clear: "started a fresh session", compact: "had its context compacted" };
function titled(text: string, tasks: Task[]) {
  return tasks.reduce((t, x) => t.replaceAll(x.id, `“${x.title}”`), text);
}
const eventLine = (tasks: Task[]) => (e: BoardEvent) => {
  const x = e as BoardEvent & { text?: string; by?: string; name?: string };
  const what = x.name ? tasks.find((t) => t.id === x.name)?.title : undefined;
  const text = x.action === "clear" ? "" : titled(x.text || "", tasks);
  return <p className="my-2 text-center text-xs text-muted-foreground">{x.by} {VERB[e.action] || e.action}{what ? ` “${what}”` : ""}{text && x.action !== "assign" ? `: ${text}` : ""}</p>;
};
const jobDivider = (tasks: Task[]) => (b: JobBlock) =>
  <div className="mt-5 mb-2 flex items-center gap-3 first:mt-0"><b className="text-sm font-semibold">{tasks.find((t) => t.id === b.name)?.title || b.name}</b>
    <span className="text-xs text-muted-foreground">given {clock(b.at)}</span><span className="h-px flex-1 bg-border" /></div>;

// ---------- the work ----------

function AddTask() {
  const [title, setTitle] = useState(""), [notes, setNotes] = useState("");
  const add = async (e: FormEvent) => {
    e.preventDefault();
    const r = await post("/api/task", { action: "add", title, notes });
    if (r.error) return say(r.error);
    setTitle(""); setNotes(""); void load();
  };
  return <form onSubmit={add} className="grid gap-2">
    <label className="sr-only" htmlFor="new-task">A new task</label>
    <div className="flex gap-2"><Input id="new-task" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Add a task: what should a worker do?" className="bg-card" />
      <Button size="sm" className="h-9" disabled={!title.trim()} aria-label="Add the task"><Plus /></Button></div>
    {title.trim() && <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} placeholder="Anything it should know (optional)"
      className="w-full resize-none rounded-md border bg-card px-3 py-2 text-sm outline-none placeholder:text-muted-foreground focus-visible:ring-3 focus-visible:ring-ring/50" />}
  </form>;
}

// given again: first to the worker that did it, which keeps what it learned of it, while it is free
const againWith = (t: Task) => () => {
  const ws = anyWorker(pool().workers()), did = ws.find((c) => c.w.name === t.by && !c.not);
  return did ? [{ ...did, suggested: true, near: true, reason: `did it before; keeps its context` }, ...ws.filter((c) => c !== did).map((c) => ({ ...c, suggested: false }))] : ws;
};

// who has a task now, in its state: red while it asks you; a click opens its thread
function Holder({ t, open }: { t: Task; open: (worker: string) => void }) {
  const w = useBoard().workers.find((x) => x.name === t.by), asks = !!w && waits(w);
  return <button type="button" onClick={() => open(t.by!)} title={w ? `${w.name}: ${says(w.status)}` : undefined}
    className={cn("inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 font-medium", asks ? "bg-asking/10 text-asking hover:bg-asking/15" : "bg-muted text-foreground hover:bg-muted/70")}>
    <span className={cn("size-1.5 rounded-full", asks ? "bg-asking motion-safe:animate-pulse" : t.state === "working" ? "bg-doing" : "bg-queued")} />
    {t.state === "queued" ? `queued for ${t.by}` : asks ? `${t.by} ${stateOf(w!.status)?.word || "waits for you"}` : `with ${t.by}`}</button>;
}

function TaskRow({ t, open }: { t: Task; open: (worker: string) => void }) {
  const remove = () => void post("/api/task", { action: "delete", id: t.id }).then(() => { say(`Deleted “${t.title}”`); void load(); });
  return <li className="group grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-3 gap-y-1.5 border-b px-1 py-3 last:border-b-0">
    <div className="min-w-0"><p className={cn("text-sm leading-snug font-medium", t.state === "done" && "text-muted-foreground")}>{t.title}</p>
      {t.notes && <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{t.notes}</p>}</div>
    <button type="button" onClick={remove} aria-label={`Delete “${t.title}”`} title="Delete the task"
      className="rounded p-0.5 text-muted-foreground opacity-0 group-hover:opacity-100 hover:text-foreground focus-visible:opacity-100"><Trash2 className="size-3.5" /></button>
    <div className="col-span-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
      {t.state === "working" || t.state === "queued"
        ? <Holder t={t} open={open} />
        : <GiveButton kind="task" name={t.id} small verb={t.state === "done" ? "Again with" : "Give to"} candidates={t.state === "done" ? againWith(t) : undefined} />}
      {t.state === "done" && <span>done by {t.by}, {clock(t.since)}</span>}
      {t.state === "back" && <span>taken back from {t.by}</span>}
    </div>
  </li>;
}

const GROUPS: [string, (t: Task) => boolean, string][] = [
  ["To do", (t) => t.state === "open" || t.state === "back", "Nothing to do. Add a task above."],
  ["In progress", (t) => t.state === "working" || t.state === "queued", ""],
  ["Done", (t) => t.state === "done", ""],
];

function Work({ open, shown }: { open: (worker: string) => void; shown: string | null }) {
  const { tasks, workers } = useBoard();
  const waiting = workers.filter((w) => waits(w) && w.name !== shown);
  return <section aria-label="The work" className="flex min-w-0 flex-col gap-4 lg:min-h-0 lg:overflow-y-auto lg:pr-1">
    <AddTask />
    {waiting.length > 0 && <div className="grid gap-2"><h2 className="text-sm font-semibold text-asking">Waiting on you</h2>
      {waiting.map((w) => <NeedRow key={w.name} w={w} onOpen={open} />)}</div>}
    {GROUPS.map(([label, of, empty]) => {
      const ts = tasks.filter(of);
      if (!ts.length && !empty) return null;
      return <div key={label}><h2 className="flex items-baseline gap-2 text-sm font-semibold">{label}<span className="text-xs font-normal text-muted-foreground">{ts.length || ""}</span></h2>
        {ts.length ? <ul className="mt-1">{ts.map((t) => <TaskRow key={t.id} t={t} open={open} />)}</ul> : <p className="mt-1 text-xs text-muted-foreground">{empty}</p>}</div>;
    })}
  </section>;
}

// ---------- the crew ----------

function AddWorker({ done }: { done: (name: string) => void }) {
  const [opened, setOpened] = useState(false), [kind, setKind] = useState("fake"), [folder, setFolder] = useState("/tmp");
  const join = async (e: FormEvent) => {
    e.preventDefault();
    const r = await post<{ name: string }>("/api/join", { kind, folder });
    if (r.error) return say(r.error);
    say(`${r.name} joined, running ${kind} in ${folder}`); setOpened(false); done(r.name); void load();
  };
  if (!opened) return <Button size="sm" variant="outline" className="h-8 shrink-0 bg-card" onClick={() => setOpened(true)}><Plus />Add a worker</Button>;
  return <form onSubmit={join} className="flex shrink-0 items-center gap-1.5 rounded-md border bg-card p-1">
    <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Its agent" className="h-7 rounded border-0 bg-transparent text-sm outline-none">
      <option value="fake">Fake agent (echoes)</option><option value="demo">Demo agent (a scripted job)</option><option value="claude">Claude Code</option><option value="grok">Grok</option></select>
    <Input value={folder} onChange={(e) => setFolder(e.target.value)} aria-label="The folder it works in" title="The folder it works in" className="h-7 w-28" />
    <Button size="sm" className="h-7">Start it</Button>
    <button type="button" onClick={() => setOpened(false)} aria-label="Cancel" className="p-1 text-muted-foreground hover:text-foreground"><X className="size-3.5" /></button>
  </form>;
}

function Crew({ shown, open }: { shown: string | null; open: (name: string) => void }) {
  const { workers } = useBoard();
  return <nav aria-label="The workers" className="flex min-w-0 items-center gap-1.5 overflow-x-auto">
    {workers.map((w) => <button key={w.name} type="button" onClick={() => open(w.name)} aria-current={w.name === shown ? "true" : undefined} title={`${w.name}: ${says(w.status)}`}
      className={cn("inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-sm transition-colors",
        w.name === shown ? "border-primary bg-primary/8 font-semibold" : "bg-card hover:bg-muted", waits(w) && w.name !== shown && "border-asking/50")}>
      <StateDot name={w.name} st={w.status} />{w.name}<span className={cn("text-xs font-normal", waits(w) ? "text-asking" : "text-muted-foreground")}>{waits(w) ? stateOf(w.status)?.word : w.job ? "working" : "free"}</span></button>)}
    <AddWorker done={open} />
  </nav>;
}

// ---------- a worker's thread ----------

function Thread({ name }: { name: string }) {
  const { workers, tasks } = useBoard(), w = workers.find((x) => x.name === name);
  const [blocks, setBlocks] = useState<Block[]>();
  useEffect(() => {
    let live = true;
    const read = () => fetch(`/api/timeline?name=${encodeURIComponent(name)}`).then((r) => r.json()).then((b) => { if (live) setBlocks(b); });
    setBlocks(undefined); void read(); const t = setInterval(read, 2000);
    return () => { live = false; clearInterval(t); };
  }, [name]);
  return <section aria-label={`${name}'s thread`} className="flex h-full min-h-0 flex-col overflow-hidden rounded-xl border bg-card">
    <Header w={w} name={name} tasks={tasks} />
    <WorkerThread name={name} w={w} blocks={blocks} cwd={w?.cwd} renderEvent={eventLine(tasks)} renderJob={jobDivider(tasks)} footer={w && <NeedsYou w={w} />}
      className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)_auto] bg-background/60" />
  </section>;
}

function Header({ w, name, tasks }: { w?: Worker; name: string; tasks: Task[] }) {
  const [removing, setRemoving] = useState(false);
  const act = (action: string, msg: string) => void post("/api/act", { worker: name, action }).then((r) => { say(r.error || msg); void load(); });
  const on = w?.job && tasks.find((t) => t.id === w.job!.name)?.title;
  return <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b px-4 py-2.5">
    <div className="flex min-w-0 items-center gap-2"><b className="text-base">{name}</b>{w && <StateBadge st={w.status} small />}</div>
    <span className="min-w-0 truncate text-xs text-muted-foreground">{!w ? "left the board" : on ? `on “${on}”` : `in ${home(w.cwd)}`}{w?.live?.since && `, since ${ago(w.live.since)}`}</span>
    {w && <div className="ml-auto flex items-center gap-1.5"><CtxBar w={w} compact />
      <Button size="sm" variant="ghost" className="h-7 text-xs" title="A fresh session: what it was given waits for your next message" onClick={() => act("clear", `${name} starts a fresh session`)}>Clear</Button>
      {removing
        ? <span className="flex items-center gap-1 text-xs">Remove {name}?<Button size="sm" variant="destructive" className="h-7 text-xs" onClick={() => act("remove", `${name} left the board`)}>Remove</Button>
            <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => setRemoving(false)}>Keep</Button></span>
        : <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => setRemoving(true)}>Remove</Button>}</div>}
  </div>;
}

// ---------- the board ----------

export function App() {
  const { workers } = useBoard(), said = useSaid();
  const [open, setOpen] = useState<string | null>(null);
  const shown = open && workers.some((w) => w.name === open) ? open : workers[0]?.name ?? null;
  return <div className="grid h-dvh grid-rows-[auto_minmax(0,1fr)] bg-background text-foreground">
    <header className="flex min-w-0 items-center gap-4 border-b bg-card px-3 py-2.5 sm:px-4">
      <h1 className="shrink-0 text-sm"><b className="font-semibold">acppool</b><span className="text-muted-foreground"> example board</span></h1>
      <Crew shown={shown} open={setOpen} />
    </header>
    <main className="grid min-h-0 gap-4 p-3 sm:p-4 max-lg:grid-cols-[minmax(0,1fr)] max-lg:grid-rows-[auto_minmax(32rem,1fr)] max-lg:overflow-y-auto lg:grid-cols-[minmax(20rem,26rem)_minmax(0,1fr)]">
      <Work open={setOpen} shown={shown} />
      {shown ? <Thread name={shown} />
        : <div className="grid place-items-center rounded-xl border border-dashed bg-card p-8 text-center text-sm text-muted-foreground">
            <p>No workers yet. Add one above: the fake agent echoes and needs nothing installed.</p></div>}
    </main>
    <p role="status" aria-live="polite" className={cn("pointer-events-none fixed bottom-4 left-4 rounded-full bg-foreground px-3 py-1.5 text-sm text-background shadow-md transition-opacity", said ? "opacity-100" : "opacity-0")}>{said}</p>
  </div>;
}
