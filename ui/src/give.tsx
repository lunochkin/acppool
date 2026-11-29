// "Give to <worker>": a button for any piece of a board's work. Held already, it says by whom (red while that worker
// asks you). Else its main part gives the work to the board's suggested worker in one click, and its arrow opens a
// menu to choose another, with a note. The board says who can take it and why (candidates), and may open a menu of
// its own (onMenu); without one the menu here lists every worker that is not gone, the free ones first.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { pool } from "./setup.js";
import { isFree, says } from "./states.js";
import type { Worker } from "./types.js";

// a worker the work can go to: suggested is the one a click gives it to; near, it keeps the work's context (given to
// it even when busy); not, why it cannot take it
export interface Candidate { w: Worker; suggested?: boolean; near?: boolean; reason?: string; not?: string }

const nth = (n: number) => n === 1 ? "2nd" : n === 2 ? "3rd" : `${n + 1}th`;
// what giving it to w does, in a few words: starts now, or where it lands in its queue
export const lands = (w: Worker) => isFree(w) ? "starts now" : (w.queue || []).length ? `${nth((w.queue || []).length)} in its queue` : "next, after its current job";
export const canTake = (c: Candidate) => !c.not && c.w.status !== "gone";

// every worker not gone, the free ones suggested first
export const anyWorker = (ws: Worker[]): Candidate[] => [...ws].sort((a, b) => Number(isFree(b)) - Number(isFree(a)))
  .map((w, i) => ({ w, suggested: i === 0 && isFree(w), reason: isFree(w) ? "free" : `${says(w.status)}${w.job ? `: ${w.job.name}` : ""}`, not: w.status === "gone" ? "gone" : undefined }));

export function giveIt(w: Worker, kind: string, name: string, note = "") {
  return pool().give(w.name, { kind, name, ...(note ? { note } : {}) }, isFree(w) ? `Given to ${w.name}; it starts now` : `Queued for ${w.name}, ${lands(w)}`);
}

// who holds a piece of work: its name, a link to it; red while it asks you
function Held({ asks, small, title, onClick, children }: { asks: boolean; small?: boolean; title: string; onClick?: () => void; children: ReactNode }) {
  return <span role="link" tabIndex={0} title={title} onClick={onClick} onKeyDown={(e) => { if (e.key === "Enter") onClick?.(); }}
    className={cn("inline-flex cursor-pointer items-center gap-1 rounded-md px-2.5 font-medium whitespace-nowrap transition-colors [&_b]:font-semibold", small ? "h-7 text-xs" : "h-8 text-sm",
      asks ? "animate-pulse bg-asking text-white hover:bg-asking/90" : "bg-queued/10 text-queued hover:bg-queued/15")}>{children}</span>;
}

export interface GiveProps {
  kind: string; name: string; small?: boolean;  // kind "": held by whoever holds that name, whatever its kind
  verb?: string;  // what the button does to whom: "Give to" else; "Review by", say
  candidates?: () => Candidate[];
  onMenu?: (anchor: Element) => void;
  onHolder?: (worker: string) => void;  // a click on who holds it: to its worker's page, say
  held?: (o: { w: Worker; holds: boolean; asks: boolean }) => ReactNode;  // how it says who holds it; "with ada" else
  holderTitle?: (o: { w: Worker; holds: boolean; asks: boolean }) => string;
  arrowHint?: string;  // what its menu chooses, for the button's title: "another worker or a note" else
}

export function GiveButton({ kind, name, small, verb = "Give to", candidates, onMenu, onHolder, held, holderTitle, arrowHint = "another worker or a note" }: GiveProps) {
  const ws = pool().workers() || [];
  const [open, setOpen] = useState(false);
  if (!ws.length) return null;
  const is = (x: { kind: string; name: string } | null | undefined) => !!x && x.name === name && (!kind || x.kind === kind);
  const holder = ws.find((w) => is(w.job)), queued = ws.find((w) => (w.queue || []).some(is));
  const owner = holder || queued, asks = !!holder && ["asking", "approve"].includes(holder.status);
  const o = owner && { w: owner, holds: !!holder, asks };
  if (o) return <Held asks={asks} small={small} onClick={onHolder && (() => onHolder(o.w.name))}
    title={holderTitle ? holderTitle(o) : `${o.w.name}${asks ? " asks you a question" : holder ? " has it" : " has it queued"}`}>
    {held ? held(o) : asks ? <><b>{o.w.name}</b> asks you</> : <>{holder ? "with" : "queued for"} <b>{o.w.name}</b></>}</Held>;
  const rows = (candidates || (() => anyWorker(ws)))();
  const r = rows.find((x) => canTake(x) && x.suggested), sure = r && (r.near || isFree(r.w)) ? r.w : null;
  const h = small ? "h-7 text-xs" : "h-8";
  const arrow = <Button size="sm" variant="outline" aria-haspopup="menu" aria-label={`Choose ${arrowHint}`} className={cn(h, "-ml-px rounded-l-none bg-card px-1.5")}
    onClick={onMenu ? (e) => onMenu(e.currentTarget.parentElement!) : () => setOpen(!open)}><ChevronDown className="size-3.5 text-muted-foreground" /></Button>;
  const main = sure
    ? <Button size="sm" variant="outline" className={cn(h, "rounded-r-none bg-card px-2.5")} onClick={() => void giveIt(sure, kind, name)}
        title={`${isFree(sure) ? `Give it to ${sure.name}; it starts now` : `Queue it for ${sure.name}, ${lands(sure)}`}${r!.near ? `: ${r!.reason || `${sure.name} keeps its context`}` : ""}. The arrow chooses ${arrowHint}`}>
        <span className={cn("size-1.5 rounded-full", isFree(sure) ? "bg-doing" : "bg-queued")} />{isFree(sure) ? verb : "Queue for"} <b className="font-semibold">{sure.name}</b></Button>
    : <Button size="sm" variant="outline" aria-haspopup="menu" className={cn(h, "rounded-r-none bg-card px-2.5")} onClick={onMenu ? (e) => onMenu(e.currentTarget.parentElement!) : () => setOpen(!open)}>
        {small ? (verb === "Give to" ? "Assign…" : `${verb}…`) : `${verb} a worker…`}</Button>;
  if (onMenu) return <span className="inline-flex">{main}{arrow}</span>;
  return <Drop open={open} close={() => setOpen(false)} anchor={<span className="inline-flex">{main}{arrow}</span>}>
    <GiveMenu kind={kind} name={name} rows={rows} done={() => setOpen(false)} /></Drop>;
}

// a panel under its anchor, shut by a click elsewhere or Escape: markup of its own, so the button needs no shadcn
// flavour (Radix or Base UI)
function Drop({ open, close, anchor, children }: { open: boolean; close: () => void; anchor: ReactNode; children: ReactNode }) {
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) close(); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open, close]);
  return <span ref={box} className="relative inline-flex">{anchor}
    {open && <div role="dialog" className="absolute top-full left-0 z-50 mt-1 w-80 rounded-lg border bg-popover p-3 text-popover-foreground shadow-md">{children}</div>}</span>;
}

// who, then a note, then one button that says what happens
export function GiveMenu({ kind, name, rows, done }: { kind: string; name: string; rows: Candidate[]; done?: () => void }) {
  const open = rows.filter(canTake), shut = rows.filter((x) => !canTake(x));
  const [picked, setPick] = useState(""), [note, setNote] = useState("");
  const pick = picked && open.some((x) => x.w.name === picked) ? picked : (open.find((x) => x.suggested) || open[0])?.w.name || "";
  const w = open.find((x) => x.w.name === pick)?.w;
  return <div className="grid gap-2 text-sm">
    <div className="grid gap-1" role="radiogroup" aria-label="The worker">{open.map((x) => <button key={x.w.name} type="button" role="radio" aria-checked={x.w.name === pick}
      onClick={() => setPick(x.w.name)} className={cn("flex items-baseline gap-2 rounded-md border px-2 py-1 text-left", x.w.name === pick ? "border-primary ring-1 ring-primary" : "bg-card hover:bg-accent")}>
      <b className="font-semibold">{x.w.name}</b><span className="truncate text-xs text-muted-foreground">{x.reason || (isFree(x.w) ? "free" : says(x.w.status))}</span></button>)}
      {shut.map((x) => <span key={x.w.name} className="flex gap-2 px-2 text-xs text-muted-foreground"><b>{x.w.name}</b>{x.not}</span>)}</div>
    <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="A note for it (optional)" className="h-8 bg-card" />
    <Button size="sm" disabled={!w} onClick={() => { if (w) void giveIt(w, kind, name, note.trim()).then((ok) => ok && done?.()); }}>
      {!w ? "Choose a worker" : isFree(w) ? `Give it to ${w.name}; it starts now` : `Queue it for ${w.name}, ${lands(w)}`}</Button></div>;
}
