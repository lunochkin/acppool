// A worker's timeline, in time, from acppool.sessions.blocks: each job given it as a divider, each turn of its
// session folded to its steps, cut at each board event while it ran, the words it ended on. The board draws its own
// events (renderEvent) and may draw its job dividers (renderJob); wrap places each block, in a virtual scroller say.
import { useState, type ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";
import { Message, MessageContent, MessageHeader } from "./prims/message.js";
import { Bubble, BubbleContent } from "./prims/bubble.js";
import { Marker, MarkerContent } from "./prims/marker.js";
import { pool } from "./setup.js";
import { splitLead } from "./text.js";
import { Clock } from "./kit.js";
import { Steps } from "./steps.js";
import type { Step, Worker } from "./types.js";

// a board's event as the timeline carries it: its own fields beside these
export interface BoardEvent { at: string; action: string }
export interface Turn { type: "turn"; at: string; end: string | null; stop: string | null; brief: string; steps: Step[]; final: string; after: BoardEvent[] }
export interface JobBlock { type: "job"; at: string; kind: string; name: string; note?: string; [k: string]: unknown }
export type Block = JobBlock | Turn | { type: "event"; at: string; ev: BoardEvent } | { type: "sys"; at: string; text: string };

// what you unfolded or folded, by worker and turn: it survives a redraw and a visit elsewhere
const folds: Record<string, boolean> = {};
function useFold(key: string, byDefault: boolean): [boolean, () => void] {
  const [, bump] = useState(0);
  const open = folds[key] ?? byDefault;
  return [open, () => { folds[key] = !open; bump((n) => n + 1); }];
}

const plural = (n: number, one: string) => `${n} ${n === 1 ? one : `${one}s`}`;
const secs = (from: string, to: string) => Math.max(0, Math.round((Date.parse(to) - Date.parse(from)) / 1000));
const took = (s: number) => s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min ${s % 60 ? `${s % 60} s` : ""}`.trim() : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
const ENDED: Record<string, string> = { cancelled: "Stopped", max_tokens: "Cut off", refusal: "Refused" };
export const eventKey = (ev: BoardEvent) => { const x = ev as BoardEvent & Record<string, unknown>; return `${x.at}|${x.action}|${String(x.by ?? "")}|${String(x.name ?? x.target ?? "")}`; };

// the job's head: what it is and when it was given
export function JobDivider({ b, children }: { b: JobBlock; children?: ReactNode }) {
  const title = pool().jobTitle({ kind: b.kind, name: b.name, at: b.at, note: b.note });
  return <Marker className="mt-5 gap-2.5 text-foreground first:mt-0">
    <span className="line-clamp-1 text-ui font-semibold" title={title}>{pool().inline(title)}</span>
    <span className="shrink-0 text-xs text-muted-foreground">{b.kind} <code>{b.name}</code> · given <Clock at={b.at} /></span>
    <span className="h-px min-w-6 flex-1 bg-border" />{children}</Marker>;
}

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

// a part's steps folded to a line: open while it runs
function StepsFold({ steps, label, live, fold, cwd }: { steps: Step[]; label: string; live: boolean; fold: string; cwd?: string }) {
  const [open, toggle] = useFold(fold, live);
  if (!steps.length) return null;
  return <div className="min-w-0">
    <button type="button" aria-expanded={open} onClick={toggle} className="-ml-1.5 flex items-center gap-1.5 rounded-md px-1.5 py-1 text-ui text-muted-foreground hover:bg-muted hover:text-foreground">
      <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} /><span className={cn(live && "shimmer")}>{label}</span></button>
    {open && <div className="mt-1 ml-1.5 border-l-2 pl-4"><Steps steps={steps} cwd={cwd} /></div>}</div>;
}

// the words a turn ended on; folded, their first sentence and a way to the rest
function Final({ who, at, text, folded, onFold }: { who: string; at: string; text: string; folded?: () => void; onFold?: () => void }) {
  const p = pool(), [lead, rest] = splitLead(text);
  return <Message><MessageContent className="w-full">
    <MessageHeader className="px-0 font-normal"><b className="font-semibold text-foreground/80">{who}</b><span className="mx-1">·</span><Clock at={at} />
      {onFold && <button type="button" onClick={onFold} className="ml-2 hover:text-foreground">fold</button>}</MessageHeader>
    <Bubble variant="ghost" className="max-w-full"><BubbleContent className="text-sm leading-relaxed">
      {folded ? <div className="text-foreground/75">{p.inline(lead)}{rest && <button type="button" onClick={folded} className="ml-1.5 text-xs text-muted-foreground hover:text-foreground">
        show the rest</button>}</div>
        : <div className="grid gap-1.5 [&_ol]:list-decimal [&_ol]:pl-5 [&_ul]:list-disc [&_ul]:pl-5">{p.md(text)}</div>}</BubbleContent></Bubble></MessageContent></Message>;
}

// a turn: the brief it was sent, if a job's; its steps folded to a line, open while it runs, split at each event
// while it ran; the words it ended on (folded to their first line when it asked or reported: it said it there)
function TurnView({ t, live, who, cwd, renderEvent }: { t: Turn; live: boolean; who: string; cwd?: string; renderEvent: (ev: BoardEvent) => ReactNode }) {
  const p = pool(), [brief, toggleBrief] = useFold(`${who}|${t.at}|brief`, false);
  const reported = t.after.some((e) => e.action === "ask" || e.action === "done"), [finalOpen, toggleFinal] = useFold(`${who}|${t.at}|final`, false);
  const parts = splitTurn(t);
  return <>
    {t.brief && <Message align="end"><MessageContent><Bubble align="end" variant="tinted" className="max-w-[80%]"><BubbleContent className="rounded-tr-sm">
      <div className="flex items-baseline gap-1.5 text-xs">The board sent its job<span className="ml-auto pl-3 text-xs text-muted-foreground"><Clock at={t.at} /></span></div>
      <button type="button" aria-expanded={brief} onClick={toggleBrief} className="mt-0.5 flex items-center gap-1 text-left text-ui text-foreground/80 hover:text-foreground">
        <ChevronRight className={cn("size-3.5 shrink-0 transition-transform", brief && "rotate-90")} />{brief ? "The brief" : <span className="line-clamp-1">{p.inline(t.brief.split("\n").find((l) => l.trim() && !l.startsWith("You are ")) || "")}</span>}</button>
      {brief && <pre className="mt-1.5 max-h-80 overflow-auto rounded-md bg-card p-2 font-mono text-xs whitespace-pre-wrap">{t.brief}</pre>}</BubbleContent></Bubble></MessageContent></Message>}
    {parts.map((x, i) => {
      const last = i === parts.length - 1, n = plural(x.steps.filter((s) => s.kind === "tool").length, "step");
      const label = last && live ? `Working · ${n} so far` : last ? `${t.stop && ENDED[t.stop] || "Worked"} ${took(secs(x.from, t.end || x.from))} · ${n}` : `Worked ${took(secs(x.from, x.to))} · ${n}`;
      return <div key={x.from} className="contents">
        <StepsFold steps={x.steps} label={label} live={last && live} fold={i ? `${who}|${t.at}|${i}` : `${who}|${t.at}`} cwd={cwd} />
        {x.events.map((e) => <div key={eventKey(e)} className="contents">{renderEvent(e)}</div>)}</div>;
    })}
    {t.final && <Final who={who} at={t.end || t.at} text={t.final} folded={reported && !finalOpen ? toggleFinal : undefined} onFold={reported && finalOpen ? toggleFinal : undefined} />}
  </>;
}

export interface TimelineProps {
  blocks?: Block[]; w?: Worker; name: string; cwd?: string;
  renderEvent: (ev: BoardEvent) => ReactNode;
  renderJob?: (b: JobBlock) => ReactNode;
  wrap?: (key: string, node: ReactNode) => ReactNode;
  keyOf?: (ev: BoardEvent) => string;
}

export function Timeline({ blocks, w, name, cwd, renderEvent, renderJob, wrap, keyOf = eventKey }: TimelineProps) {
  if (!blocks) return <p className="text-sm text-muted-foreground">Reading its session…</p>;
  if (!blocks.length) return <p className="text-sm text-muted-foreground">Nothing between you yet.</p>;
  const last = blocks.findLastIndex((b) => b.type === "turn");
  const running = !!w && ["working", "reading", "approve"].includes(w.status);
  const key = (b: Block) => b.type === "job" ? `j${b.at}${b.name}` : b.type === "turn" ? `t${b.at}` : b.type === "sys" ? `s${b.at}` : keyOf(b.ev);
  const place = wrap || ((k: string, node: ReactNode) => <div key={k} className="flex flex-col gap-2.5">{node}</div>);
  return <>{blocks.map((b, i) => place(key(b), b.type === "job" ? (renderJob ? renderJob(b) : <JobDivider b={b} />)
    : b.type === "turn" ? <TurnView t={b} live={running && i === last && !b.end} who={name} cwd={cwd} renderEvent={renderEvent} />
    : b.type === "sys" ? <Marker variant="separator" className="text-xs"><MarkerContent>{b.text} · <Clock at={b.at} /></MarkerContent></Marker>
    : renderEvent(b.ev)))}</>;
}
