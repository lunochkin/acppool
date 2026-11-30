// A worker's thread on assistant-ui (@assistant-ui/react, which the board installs): the blocks acppool.sessions.blocks
// makes of its session, as assistant-ui's messages over its external-store runtime. Each turn's steps are its parts,
// each tool call a row of its own (opened, the step as Steps draws it); what you sent is yours; the board's events,
// the jobs given and what befell the agent are data parts the board draws (renderEvent, renderJob). assistant-ui keeps
// the scrolling, the running state and the composer: its files go up through the board's upload, its sends through act.
import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  AssistantRuntimeProvider, AttachmentPrimitive, ComposerPrimitive, MessagePrimitive, ThreadPrimitive, useExternalStoreRuntime,
  type AppendMessage, type AttachmentAdapter, type ExternalThreadQueueAdapter, type ThreadMessageLike, type ToolCallMessagePartProps,
} from "@assistant-ui/react";
import { Paperclip, Square } from "lucide-react";
import { cn } from "@/lib/utils";
import { answerQuestion, pool, type PoolSetup } from "./setup.js";
import { questionParts } from "./text.js";
import { OneStep } from "./steps.js";
import { Clock } from "./kit.js";
import { InlinePermission } from "./inline.js";
import type { Permission, Step, Worker } from "./types.js";

// a board's event as the thread carries it: its own fields beside these
export interface BoardEvent { at: string; action: string }
export interface Turn { type: "turn"; at: string; end: string | null; stop: string | null; brief: string; steps: Step[]; final: string; after: BoardEvent[] }
export interface JobBlock { type: "job"; at: string; kind: string; name: string; note?: string }
export type Block = JobBlock | Turn | { type: "event"; at: string; ev: BoardEvent } | { type: "sys"; at: string; text: string };

export const eventKey = (ev: BoardEvent) => { const x = ev as BoardEvent & Record<string, unknown>; return `${x.at}|${x.action}|${String(x.by ?? "")}|${String(x.name ?? x.target ?? "")}`; };

// a step's full time: the turn keeps the date, a step only its time of day (a turn past midnight moves to the next day)
function stepAt(turnAt: string, s: { at: string }) {
  const day = turnAt.slice(0, 10);
  if (s.at >= turnAt.slice(11, 19)) return `${day}T${s.at}`;
  const next = new Date(`${day}T12:00:00`); next.setDate(next.getDate() + 1);
  return `${next.toLocaleDateString("sv")}T${s.at}`;
}

export interface TurnPart { from: string; to: string; steps: Step[]; events: BoardEvent[] }
// a turn split at each board event while it ran: the steps it took before each, then the events at that moment
export function splitTurn(t: Turn): TurnPart[] {
  const cuts = [t.at, ...[...new Set(t.after.map((e) => e.at))].sort(), t.end || "9999"];
  return cuts.slice(0, -1).map((from, i) => {
    const to = cuts[i + 1], last = i === cuts.length - 2, inside = (at: string) => (i === 0 || at >= from) && (last || at < to);
    return { from, to, steps: t.steps.filter((s) => inside(stepAt(t.at, s))), events: last ? [] : t.after.filter((e) => e.at === to) };
  });
}

type Part = Exclude<ThreadMessageLike["content"], string>[number];
const json = (x: unknown) => (x && typeof x === "object" && !Array.isArray(x) ? x : { value: x ?? null }) as Record<string, never>;

// a turn's steps as parts: its words, its thoughts, its tool calls (the step itself kept as the call's artifact), the rest as data
function partsOf(steps: Step[], at: string, asks?: Permission | null): Part[] {
  return steps.map((s, i): Part => s.kind === "say" ? { type: "text", text: s.text }
    : s.kind === "thought" ? { type: "reasoning", text: s.text }
    : s.kind === "tool" ? { type: "tool-call", toolCallId: s.id || `${at}-${i}`, toolName: s.name || "tool", args: json(s.input), argsText: JSON.stringify(s.input ?? {}),
        result: s.status === "running" ? undefined : (s.output || "").trim() || "done", isError: s.status === "failed", artifact: s,
        ...(asks?.call && s.id === asks.call ? { approval: approvalOf(asks) } : {}) }
    : { type: `data-${s.kind}`, data: s });
}

// a permission its agent asks, as assistant-ui's approval on the call it is about: the agent's own options
const approvalOf = (p: Permission) => ({ id: p.call!, prompt: p.tool || undefined, display: "decision" as const,
  options: p.options.map((o) => ({ id: o.id, kind: (o.kind || "").replace(/_/g, "-"), label: o.name || o.id })) });

// the blocks as messages; yours: what the board's events say you sent (mine)
export function messagesOf(blocks: Block[], running: boolean, mine: (ev: BoardEvent) => string | null, keyOf: (ev: BoardEvent) => string, asks?: Permission | null): ThreadMessageLike[] {
  const out: ThreadMessageLike[] = [];
  const event = (e: BoardEvent) => { const text = mine(e); out.push(text ? { role: "user", id: `e${keyOf(e)}`, content: text } : { role: "assistant", id: `e${keyOf(e)}`, content: [{ type: "data-event", data: e }] }); };
  const last = blocks.findLastIndex((b) => b.type === "turn");
  blocks.forEach((b, i) => {
    if (b.type === "job") out.push({ role: "assistant", id: `j${b.at}${b.name}`, content: [{ type: "data-job", data: b }] });
    else if (b.type === "sys") out.push({ role: "assistant", id: `s${b.at}`, content: [{ type: "data-sys", data: b }] });
    else if (b.type === "event") event(b.ev);
    else {
      const live = running && i === last && !b.end;
      if (b.brief) out.push({ role: "user", id: `b${b.at}`, content: [{ type: "data-brief", data: b }] });
      splitTurn(b).forEach((p, k, all) => {
        const tail = k === all.length - 1;
        const content = [...partsOf(p.steps, `${b.at}-${k}`, i === last ? asks : null), ...(tail && b.final ? [{ type: "text", text: b.final } as Part] : [])];
        if (content.length) out.push({ role: "assistant", id: `t${b.at}-${k}`, content, status: tail && live ? { type: "running" } : { type: "complete", reason: "stop" } });
        p.events.forEach(event);
      });
    }
  });
  return out;
}

interface Drawing { renderEvent: (ev: BoardEvent) => ReactNode; renderJob?: (b: JobBlock) => ReactNode; cwd?: string }
const Board = createContext<Drawing>({ renderEvent: () => null });

const ToolCall = ({ artifact, toolName, argsText, result, approval, respondToApproval }: ToolCallMessagePartProps) => {
  const { cwd } = useContext(Board), [busy, setBusy] = useState(false);
  const step = (artifact as Step | undefined) ?? { at: "", kind: "tool", text: "", name: toolName, input: argsText, output: String(result ?? "") };
  const waits = approval && approval.approved === undefined && !approval.optionId;
  return <div className={cn("my-1", waits && "rounded-lg border border-asking/30 bg-asking/5 p-2")}><OneStep step={step} cwd={cwd} />
    {waits && <div className="mt-1.5 grid gap-1.5"><span className="text-xs font-semibold text-asking">It asks your permission for this</span>
      <span className="flex flex-wrap gap-1.5">{(approval.options || []).map((o) => <button key={o.id} type="button" disabled={busy}
        className={cn("inline-flex h-7 items-center rounded-md px-2.5 text-xs disabled:opacity-50", o.kind.startsWith("reject") ? "border bg-card" : "bg-primary text-primary-foreground")}
        onClick={() => { setBusy(true); void respondToApproval({ optionId: o.id }).finally(() => setBusy(false)); }}>{o.label || o.id}</button>)}</span></div>}</div>;
};
const EventPart = ({ data }: { data: BoardEvent }) => <>{useContext(Board).renderEvent(data)}</>;
const JobPart = ({ data: b }: { data: JobBlock }) => {
  const { renderJob } = useContext(Board), p = pool();
  return <>{renderJob ? renderJob(b) : <div className="my-3 flex items-center gap-2.5 text-ui"><b className="line-clamp-1 font-semibold">{p.inline(p.jobTitle({ kind: b.kind, name: b.name, at: b.at, note: b.note }))}</b>
    <span className="shrink-0 text-xs text-muted-foreground">{b.kind} <code>{b.name}</code> · given <Clock at={b.at} /></span><span className="h-px min-w-6 flex-1 bg-border" /></div>}</>;
};
const SysPart = ({ data }: { data: { text: string; at?: string } }) => <div className="my-1 text-center text-xs text-muted-foreground">{data.text}{data.at && <> · <Clock at={data.at} /></>}</div>;
const PlanPart = ({ data }: { data: Step }) => <div className="my-1 grid gap-0.5 rounded-md border bg-card px-3 py-2 text-xs"><span className="font-medium text-muted-foreground">Its plan</span>
  {(data.entries || []).map((e, i) => <span key={i} className={e.status === "completed" ? "text-muted-foreground line-through" : undefined}>{e.status === "completed" ? "✓" : e.status === "in_progress" ? "›" : "·"} {e.content}</span>)}</div>;
const BriefPart = ({ data: t }: { data: Turn }) => <details className="text-ui"><summary className="cursor-pointer">The board sent its job: {pool().inline(t.brief.split("\n").find((l) => l.trim() && !l.startsWith("You are ")) || "")}</summary>
  <pre className="mt-1.5 max-h-80 overflow-auto rounded-md bg-card p-2 font-mono text-xs whitespace-pre-wrap">{t.brief}</pre></details>;
const Text = ({ text }: { text: string }) => <div className="text-sm leading-relaxed">{pool().md(text)}</div>;
const Thought = ({ text }: { text: string }) => <details className="my-1 text-xs text-muted-foreground"><summary className="cursor-pointer">Thinking</summary><div className="mt-1 whitespace-pre-wrap">{text}</div></details>;
const PARTS = { Text, Reasoning: Thought, tools: { Fallback: ToolCall },
  data: { by_name: { event: EventPart, job: JobPart, sys: SysPart, plan: PlanPart, brief: BriefPart }, Fallback: SysPart } } as never;

const UserMessage = () => <MessagePrimitive.Root className="my-2 flex justify-end"><div className="max-w-[80%] rounded-2xl rounded-tr-sm bg-primary/10 px-3 py-2 text-sm"><MessagePrimitive.Parts components={PARTS} /></div></MessagePrimitive.Root>;
const AssistantMessage = () => <MessagePrimitive.Root className="my-1 min-w-0"><MessagePrimitive.Parts components={PARTS} /></MessagePrimitive.Root>;

// a send of the composer's text another way than as a message: "Send and reopen", say. False keeps the text
export interface SendAs { label: ReactNode; title?: string; send: (text: string) => Promise<boolean> }

export interface WorkerThreadProps {
  name: string; w?: Worker; blocks?: Block[]; cwd?: string;
  renderEvent: (ev: BoardEvent) => ReactNode;  // the board's card for one of its events
  renderJob?: (b: JobBlock) => ReactNode;
  mine?: (ev: BoardEvent) => string | null;  // the text you sent, for an event that is yours: drawn as your message
  keyOf?: (ev: BoardEvent) => string;
  footer?: ReactNode;  // at the thread's end, in its scroll: NeedsYou, say
  composer?: false;  // no composer: a thread to read
  tools?: ReactNode;  // the board's own buttons in the composer's bar
  sends?: SendAs[];  // the board's own ways to send what is typed
  className?: string;
}

const MINE = new Set(["message", "answer", "typed"]);
const yours = (ev: BoardEvent) => { const x = ev as BoardEvent & { text?: string }; return MINE.has(ev.action) && x.text ? x.text : null; };

// what you typed for each worker and did not send: kept when you leave its page; and each open composer, by worker
const drafts: Record<string, string> = {};
const boxes = new Map<string, { getState(): { text: string }; reset(): Promise<void>; setText(text: string): void }>();
const keep = (name: string, text: string) => { if (text) drafts[name] = text; else delete drafts[name]; };
// what is on its way to each worker, kept in the tab until the server takes it: a reload mid-send puts it back in the box
const inFlight = (name: string, text?: string) => {
  try { if (text === undefined) return sessionStorage.getItem(`acppool.sending.${name}`) || ""; if (text) sessionStorage.setItem(`acppool.sending.${name}`, text); else sessionStorage.removeItem(`acppool.sending.${name}`); }
  catch { /* no storage: only the reload's safety net is lost */ }
  return "";
};

// what is typed to a worker, taken out of its box: the note that goes with an option you choose, say
export function takeDraft(name: string): string {
  const box = boxes.get(name), text = (box ? box.getState().text : drafts[name] || "").trim();
  keep(name, "");
  void box?.reset();
  return text;
}
// each file's upload, begun when it is attached: the line the message carries for it
const uploads = new Map<string, Promise<string>>();

function attachments(): AttachmentAdapter | undefined {
  const { upload, accept } = pool() as PoolSetup;
  if (!upload) return undefined;
  return {
    accept: accept || "*",
    async *add({ file }) {
      const name = file.name || `pasted.${file.type.split("/")[1] || "bin"}`;
      const base = { id: `${Date.now()}-${Math.random().toString(36).slice(2)}`, type: file.type.startsWith("image/") ? "image" : "file", name, contentType: file.type, file };
      const line = upload(new File([file], name, { type: file.type }));
      uploads.set(base.id, line);
      yield { ...base, status: { type: "running", reason: "uploading", progress: 0 } };
      try {
        await line;
        yield { ...base, status: { type: "requires-action", reason: "composer-send" } };
      } catch (e) {
        yield { ...base, status: { type: "incomplete", reason: "error", message: String((e as Error).message || e) } };
      }
    },
    async remove(a) { uploads.delete(a.id); },
    async send(a) {
      const line = await uploads.get(a.id)!;
      uploads.delete(a.id);
      return { ...a, status: { type: "complete" }, content: [{ type: "text", text: line }] };
    },
  };
}

// a file attached, while it goes up: its name, and a way to take it off
const Attached = () => <AttachmentPrimitive.Root className="inline-flex max-w-56 items-center gap-1 rounded-md border bg-card px-2 py-0.5 text-xs">
  <span className="truncate"><AttachmentPrimitive.Name /></span><AttachmentPrimitive.Remove className="text-muted-foreground hover:text-foreground" aria-label="Remove">×</AttachmentPrimitive.Remove></AttachmentPrimitive.Root>;

export function WorkerThread(props: WorkerThreadProps) {
  return <Thread key={props.name} {...props} />;  // one runtime per worker: its own composer and draft
}

function Thread({ name, w, blocks, cwd, renderEvent, renderJob, mine = yours, keyOf = eventKey, footer, composer, tools, sends, className }: WorkerThreadProps) {
  const p = pool(), running = !!w && ["working", "reading", "approve"].includes(w.status), asking = w?.status === "asking" && !!w.question;
  const asks = w?.live?.permission, shown = asks?.call && (blocks || []).some((b) => b.type === "turn" && b.steps.some((s) => s.id === asks.call)) ? asks.call : null;
  const [plain, setPlain] = useState(false), [sending, setSending] = useState<string | null>(null);
  const deliver = async (text: string, how?: (t: string) => Promise<boolean>) => {
    setSending(text);
    inFlight(name, text);
    try { return await (how ? how(text) : asking && !plain ? answerQuestion(name, w!.question!, text, `Answered ${name}`) : p.act(name, "message", text, `Sent to ${name}`)); }
    finally { setSending(null); inFlight(name, ""); }
  };
  const send = async (m: AppendMessage) => {
    const lines = (m.attachments || []).flatMap((a) => a.content.map((c) => c.type === "text" ? c.text : ""));
    const text = [m.content.map((c) => c.type === "text" ? c.text : "").join("\n").trim(), ...lines].filter(Boolean).join("\n\n");
    keep(name, "");
    if (text && !(await deliver(text))) boxes.get(name)?.setText(text);  // not sent: back in the box
  };
  const sendRef = useRef(send);
  useLayoutEffect(() => { sendRef.current = send; });
  // the supervisor keeps a message sent mid-turn in the worker's inbox, so this queue only hands it on: the composer
  // stays open while the agent works
  const [queue] = useState<ExternalThreadQueueAdapter>(() => ({
    items: [], steerItems: [], move() {}, edit() {}, remove() {},
    enqueue: (m) => void sendRef.current(m), steer: (m) => void sendRef.current(m),
  }));
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    queue,
    messages: messagesOf(blocks || [], running, mine, keyOf, asks), isRunning: running, convertMessage: (m) => m,
    onRespondToToolApproval: async ({ optionId }) => { if (optionId) await p.act(name, "permit", optionId, `${name}: ${asks?.options.find((o) => o.id === optionId)?.name || optionId}`); },
    adapters: { attachments: attachments() },
    onNew: send,
    onCancel: async () => { await p.act(name, "interrupt", "", `${name} stopped and held`); },
  });
  useEffect(() => {
    const c = runtime.thread.composer;
    const lost = inFlight(name);
    if (lost) inFlight(name, "");
    if (drafts[name] || lost) c.setText([lost, drafts[name]].filter(Boolean).join("\n\n"));
    boxes.set(name, c);
    const off = c.subscribe(() => keep(name, c.getState().text));
    return () => { off(); if (boxes.get(name) === c) boxes.delete(name); };
  }, [runtime, name]);
  // another way to send what is typed: its text and its files' lines, the box emptied if it went
  const sendAs = async (s: SendAs) => {
    const c = runtime.thread.composer, st = c.getState();
    const lines = await Promise.all(st.attachments.map((a) => uploads.get(a.id)).filter(Boolean) as Promise<string>[]);
    const text = [st.text.trim(), ...lines].filter(Boolean).join("\n\n");
    if (!text) return;
    await c.reset();
    keep(name, "");
    if (!(await deliver(text, s.send))) c.setText(st.text);
  };
  const placeholder = asking ? (questionParts(w!.question!).options.length ? "Choose above, or write your own answer; with a choice, this is added as a note" : `Answer ${name}`)
    : running ? `Message ${name}: it reads it inside its running turn` : `Message ${name}`;
  const button = "inline-flex h-8 items-center gap-1 rounded-md px-3 text-sm";
  return <Board.Provider value={{ renderEvent, renderJob, cwd }}><InlinePermission.Provider value={shown}><AssistantRuntimeProvider runtime={runtime}>
    <ThreadPrimitive.Root className={className ?? "grid h-full min-h-0 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)_auto] bg-muted/30"}>
      <ThreadPrimitive.Viewport className="relative min-h-0 overflow-y-auto p-4">
        {!blocks ? <p className="text-sm text-muted-foreground">Reading its session…</p> : !blocks.length && <p className="text-sm text-muted-foreground">Nothing between you yet.</p>}
        <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
        {sending && <div className="my-2 flex justify-end opacity-60"><div className="max-w-[80%] rounded-2xl rounded-tr-sm bg-primary/10 px-3 py-2 text-sm">
          <div className="text-xs">You <span className="text-muted-foreground">sending…</span></div><div className="mt-0.5">{p.md(sending)}</div></div></div>}
        {footer}
        <ThreadPrimitive.ScrollToBottom className="sticky bottom-2 ml-auto grid size-7 place-items-center rounded-full border bg-card text-xs shadow-sm disabled:invisible">↓</ThreadPrimitive.ScrollToBottom>
      </ThreadPrimitive.Viewport>
      {composer !== false && w && <ComposerPrimitive.Root className="grid gap-2 border-t bg-card px-4 pt-3 pb-4">
        <ComposerPrimitive.AttachmentDropzone className={cn("grid gap-1.5 rounded-lg border bg-background px-2.5 py-2 focus-within:ring-3 focus-within:ring-ring/30 data-[dragging=true]:border-primary", asking && "border-asking")}>
          <div className="flex flex-wrap gap-1 empty:hidden"><ComposerPrimitive.Attachments components={{ Attachment: Attached }} /></div>
          <ComposerPrimitive.Input placeholder={placeholder} rows={3} className="max-h-[40vh] min-h-16 w-full resize-none bg-transparent text-sm outline-none" />
          <div className="flex items-center gap-1.5">
            {(pool() as PoolSetup).upload && <ComposerPrimitive.AddAttachment className="grid size-7 place-items-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground" title="Attach files: images reach it as images; you may also paste or drop them here"><Paperclip className="size-4" /></ComposerPrimitive.AddAttachment>}
            {tools}
            <ComposerPrimitive.Send className={cn(button, "ml-auto bg-primary text-primary-foreground disabled:opacity-50")}>{asking && !plain ? "Answer" : "Send"}</ComposerPrimitive.Send></div>
        </ComposerPrimitive.AttachmentDropzone>
        {(w.held || asking || running || sends?.length) && <div className="flex flex-wrap items-center justify-end gap-3.5 text-xs text-muted-foreground">
          {w.held && <span className="mr-auto flex items-center gap-2">Held: the board gives it no new job.
            <button type="button" className={cn(button, "h-7 border bg-card px-2.5 text-xs")} onClick={() => void p.act(name, "release", "", `${name} released`)}>Release</button></span>}
          {asking && <label className="flex items-center gap-1.5"><input type="checkbox" checked={plain} onChange={(e) => setPlain(e.target.checked)} className="size-3.5 accent-primary" /> Send as a message, not the answer</label>}
          {running && <ComposerPrimitive.Cancel className={cn(button, "h-7 border bg-card px-2.5 text-xs")} title="End its turn now, mid-step, and hold it: the board gives it nothing until you release it">
            <Square className="size-3 fill-current" />Stop</ComposerPrimitive.Cancel>}
          {sends?.map((s, i) => <button key={i} type="button" title={s.title} className={cn(button, "h-7 border bg-card px-2.5 text-xs")} onClick={() => void sendAs(s)}>{s.label}</button>)}</div>}
      </ComposerPrimitive.Root>}
    </ThreadPrimitive.Root>
  </AssistantRuntimeProvider></InlinePermission.Provider></Board.Provider>;
}
