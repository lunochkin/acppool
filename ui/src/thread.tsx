// A worker's thread on assistant-ui (@assistant-ui/react, which the board installs): the blocks acppool.sessions.blocks
// makes of its session, as assistant-ui's messages over its external-store runtime. Each turn's steps are its parts,
// each tool call a row of its own (opened, the step as Steps draws it); what you sent is yours; the board's events,
// the jobs given and what befell the agent are data parts the board draws (renderEvent, renderJob). assistant-ui keeps
// the scrolling, the running state and, unless the board brings its own (composer), the composer.
import { createContext, useContext, type ReactNode } from "react";
import {
  AssistantRuntimeProvider, ComposerPrimitive, MessagePrimitive, ThreadPrimitive, useExternalStoreRuntime,
  type AppendMessage, type ThreadMessageLike, type ToolCallMessagePartProps,
} from "@assistant-ui/react";
import { pool } from "./setup.js";
import { OneStep } from "./steps.js";
import { Clock } from "./kit.js";
import type { Step, Worker } from "./types.js";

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
function partsOf(steps: Step[], at: string): Part[] {
  return steps.map((s, i): Part => s.kind === "say" ? { type: "text", text: s.text }
    : s.kind === "thought" ? { type: "reasoning", text: s.text }
    : s.kind === "tool" ? { type: "tool-call", toolCallId: `${at}-${i}`, toolName: s.name || "tool", args: json(s.input), argsText: JSON.stringify(s.input ?? {}),
        result: s.status === "running" ? undefined : (s.output || "").trim() || "done", isError: s.status === "failed", artifact: s }
    : { type: `data-${s.kind}`, data: s });
}

// the blocks as messages; yours: what the board's events say you sent (mine)
export function messagesOf(blocks: Block[], running: boolean, mine: (ev: BoardEvent) => string | null, keyOf: (ev: BoardEvent) => string): ThreadMessageLike[] {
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
        const content = [...partsOf(p.steps, `${b.at}-${k}`), ...(tail && b.final ? [{ type: "text", text: b.final } as Part] : [])];
        if (content.length) out.push({ role: "assistant", id: `t${b.at}-${k}`, content, status: tail && live ? { type: "running" } : { type: "complete", reason: "stop" } });
        p.events.forEach(event);
      });
    }
  });
  return out;
}

interface Drawing { renderEvent: (ev: BoardEvent) => ReactNode; renderJob?: (b: JobBlock) => ReactNode; cwd?: string }
const Board = createContext<Drawing>({ renderEvent: () => null });

const ToolCall = ({ artifact, toolName, argsText, result }: ToolCallMessagePartProps) => {
  const { cwd } = useContext(Board);
  const step = (artifact as Step | undefined) ?? { at: "", kind: "tool", text: "", name: toolName, input: argsText, output: String(result ?? "") };
  return <div className="my-1"><OneStep step={step} cwd={cwd} /></div>;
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

export interface WorkerThreadProps {
  name: string; w?: Worker; blocks?: Block[]; cwd?: string;
  renderEvent: (ev: BoardEvent) => ReactNode;  // the board's card for one of its events
  renderJob?: (b: JobBlock) => ReactNode;
  mine?: (ev: BoardEvent) => string | null;  // the text you sent, for an event that is yours: drawn as your message
  keyOf?: (ev: BoardEvent) => string;
  footer?: ReactNode;  // at the thread's end, in its scroll: NeedsYou, say
  composer?: ReactNode | false;  // the board's own, below the thread; false none; else assistant-ui's, sending through act
  className?: string;
}

const MINE = new Set(["message", "answer", "typed"]);
const yours = (ev: BoardEvent) => { const x = ev as BoardEvent & { text?: string }; return MINE.has(ev.action) && x.text ? x.text : null; };

export function WorkerThread({ name, w, blocks, cwd, renderEvent, renderJob, mine = yours, keyOf = eventKey, footer, composer, className }: WorkerThreadProps) {
  const running = !!w && ["working", "reading", "approve"].includes(w.status);
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages: messagesOf(blocks || [], running, mine, keyOf), isRunning: running, convertMessage: (m) => m,
    onNew: async (m: AppendMessage) => {
      const text = m.content.map((c) => c.type === "text" ? c.text : "").join("\n").trim();
      if (text) await pool().act(name, w?.status === "asking" ? "answer" : "message", text, `Sent to ${name}`);
    },
    onCancel: async () => { await pool().act(name, "interrupt", "", `${name} stopped`); },
  });
  return <Board.Provider value={{ renderEvent, renderJob, cwd }}><AssistantRuntimeProvider runtime={runtime}>
    <ThreadPrimitive.Root className={className ?? "grid h-full min-h-0 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)_auto] bg-muted/30"}>
      <ThreadPrimitive.Viewport className="relative min-h-0 overflow-y-auto p-4">
        {!blocks ? <p className="text-sm text-muted-foreground">Reading its session…</p> : !blocks.length && <p className="text-sm text-muted-foreground">Nothing between you yet.</p>}
        <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
        {footer}
        <ThreadPrimitive.ScrollToBottom className="sticky bottom-2 ml-auto grid size-7 place-items-center rounded-full border bg-card text-xs shadow-sm disabled:invisible">↓</ThreadPrimitive.ScrollToBottom>
      </ThreadPrimitive.Viewport>
      {composer === undefined ? <ComposerPrimitive.Root className="flex items-end gap-2 border-t bg-card p-2">
        <ComposerPrimitive.Input placeholder={w?.status === "asking" ? `Answer ${name}` : `Message ${name}`} className="max-h-40 min-h-9 flex-1 resize-none rounded-md border bg-background px-2 py-1.5 text-sm" />
        <ThreadPrimitive.If running={false}><ComposerPrimitive.Send className="h-9 rounded-md bg-primary px-3 text-sm text-primary-foreground">Send</ComposerPrimitive.Send></ThreadPrimitive.If>
        <ThreadPrimitive.If running><ComposerPrimitive.Cancel className="h-9 rounded-md border px-3 text-sm">Stop</ComposerPrimitive.Cancel></ThreadPrimitive.If>
      </ComposerPrimitive.Root> : composer || null}
    </ThreadPrimitive.Root>
  </AssistantRuntimeProvider></Board.Provider>;
}
