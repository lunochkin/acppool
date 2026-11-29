// acppool's example board: tasks you write, each given to a worker with one button; the workers, what waits on you,
// and the thread of the one you open. Everything about the workers is acppool's components.
import { useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { CtxBar, GiveButton, NeedRow, NeedsYou, StateBadge, StateDot, WorkerThread, waits, type Block, type BoardEvent } from "./acppool/index.js";
import { load, post, say, useBoard, useSaid, type Task } from "./board.js";

// what the board did, as a line in a worker's thread: given a task, told, answered, ...
const VERB: Record<string, string> = { assign: "was given", queue: "queued", message: "you told it", answer: "you answered", permit: "you allowed",
  drop: "you dropped", takeback: "you took back", hold: "was held", release: "was released", join: "joined", leave: "left", interrupt: "was stopped", clear: "was cleared" };
const eventLine = (e: BoardEvent) => {
  const x = e as BoardEvent & { text?: string; by?: string };
  return <div className="my-1.5 text-center text-xs text-muted-foreground">{x.by} {VERB[e.action] || e.action}{x.text ? `: ${x.text}` : ""}</div>;
};

function Tasks({ tasks }: { tasks: Task[] }) {
  const [title, setTitle] = useState(""), [notes, setNotes] = useState("");
  const add = async () => {
    const r = await post("/api/task", { action: "add", title, notes });
    if (r.error) return say(r.error);
    setTitle(""); setNotes(""); void load();
  };
  return <section className="grid gap-2">
    <h2 className="text-sm font-semibold">Tasks</h2>
    <form className="grid gap-1.5 rounded-lg border bg-card p-3" onSubmit={(e) => { e.preventDefault(); void add(); }}>
      <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="A task: what a worker should do" />
      <Input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Notes (optional)" />
      <Button size="sm" className="justify-self-start" disabled={!title.trim()}><Plus />Add the task</Button>
    </form>
    {tasks.map((t) => <div key={t.id} className="grid gap-1.5 rounded-lg border bg-card p-3">
      <div className="flex items-start gap-2"><b className="flex-1 text-sm font-semibold">{t.title}</b>
        <button type="button" aria-label="Delete the task" className="text-muted-foreground hover:text-foreground" onClick={() => void post("/api/task", { action: "delete", id: t.id }).then(load)}><Trash2 className="size-4" /></button></div>
      {t.notes && <p className="text-xs text-muted-foreground">{t.notes}</p>}
      <div><GiveButton kind="task" name={t.id} small /></div></div>)}
    {!tasks.length && <p className="text-xs text-muted-foreground">No tasks yet: add one, then give it to a worker.</p>}
  </section>;
}

function Workers({ open, setOpen }: { open: string | null; setOpen: (n: string) => void }) {
  const { workers } = useBoard();
  const [kind, setKind] = useState("fake"), [folder, setFolder] = useState("/tmp");
  const join = async () => {
    const r = await post<{ name: string }>("/api/join", { kind, folder });
    if (r.error) return say(r.error);
    say(`${r.name} joined, running ${kind}`); setOpen(r.name); void load();
  };
  return <section className="grid gap-2">
    <h2 className="text-sm font-semibold">Workers</h2>
    <form className="flex flex-wrap gap-1.5 rounded-lg border bg-card p-3" onSubmit={(e) => { e.preventDefault(); void join(); }}>
      <select value={kind} onChange={(e) => setKind(e.target.value)} className="h-8 rounded-md border bg-background px-2 text-sm" aria-label="Its agent">
        <option value="fake">fake (echoes)</option><option value="claude">claude</option></select>
      <Input value={folder} onChange={(e) => setFolder(e.target.value)} className="h-8 w-40 flex-1" aria-label="Its folder" />
      <Button size="sm"><Plus />Start a worker</Button>
    </form>
    {workers.map((w) => <button key={w.name} type="button" onClick={() => setOpen(w.name)}
      className={`grid gap-1 rounded-lg border bg-card p-3 text-left ${open === w.name ? "ring-2 ring-primary/40" : "hover:bg-muted/40"}`}>
      <span className="flex items-center gap-2"><StateDot name={w.name} st={w.status} /><b className="text-sm">{w.name}</b><StateBadge st={w.status} small /><span className="ml-auto"><CtxBar w={w} compact /></span></span>
      <span className="truncate text-xs text-muted-foreground">{w.job ? `on ${w.job.name}` : "no job"} · {w.cwd}</span></button>)}
  </section>;
}

function Thread({ name }: { name: string }) {
  const { workers } = useBoard(), w = workers.find((x) => x.name === name);
  const [blocks, setBlocks] = useState<Block[]>();
  useEffect(() => {
    let live = true;
    const read = () => fetch(`/api/timeline?name=${encodeURIComponent(name)}`).then((r) => r.json()).then((b) => { if (live) setBlocks(b); });
    void read(); const t = setInterval(read, 2000);
    return () => { live = false; clearInterval(t); };
  }, [name]);
  return <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-lg border bg-card">
    <div className="flex items-center gap-2 border-b px-3 py-2"><b className="text-sm">{name}</b>{w && <StateBadge st={w.status} small />}</div>
    <WorkerThread name={name} w={w} blocks={blocks} cwd={w?.cwd} renderEvent={eventLine} footer={w && <NeedsYou w={w} />} className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)_auto]" />
  </div>;
}

export function App() {
  const { tasks, workers } = useBoard(), said = useSaid();
  const [open, setOpen] = useState<string | null>(null);
  const shown = open && workers.some((w) => w.name === open) ? open : workers[0]?.name ?? null;
  const waiting = workers.filter(waits);
  return <div className="grid h-screen grid-rows-[auto_minmax(0,1fr)]">
    <header className="flex items-center gap-3 border-b bg-card px-4 py-2.5"><b>acppool</b><span className="text-sm text-muted-foreground">example board</span>
      <span className="ml-auto text-sm text-muted-foreground">{said}</span></header>
    <main className="grid min-h-0 grid-cols-[22rem_minmax(0,1fr)] gap-4 p-4">
      <div className="grid content-start gap-5 overflow-y-auto pr-1"><Tasks tasks={tasks} /><Workers open={shown} setOpen={setOpen} /></div>
      <div className="grid min-h-0 grid-rows-[auto_minmax(0,1fr)] gap-3">
        <div className="grid gap-2">{waiting.map((w) => <NeedRow key={w.name} w={w} onOpen={setOpen} />)}</div>
        {shown ? <Thread name={shown} /> : <div className="grid place-items-center rounded-lg border bg-card text-sm text-muted-foreground">Start a worker to see its thread here.</div>}
      </div>
    </main>
  </div>;
}
