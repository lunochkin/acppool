// A question an agent asks: its context, its lettered options with the recommended one marked, each a Choose button
// while it waits; several asked together, an option or your own answer for each, sent as one. `onChoose` and
// `onAnswers` send the answer (the board words it); `extra` is an optional checkbox whose value goes with it.
import { useState } from "react";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { pool } from "./setup.js";
import { SmallButton } from "./kit.js";
import { questionParts } from "./text.js";
import type { QPart } from "./types.js";

export type Q = { text: string; options?: string[]; recommend?: string | null; parts?: QPart[] };
export interface Answering {
  onChoose?: (key: string, text: string, extra: boolean) => void;
  onAnswers?: (answers: string[], extra: boolean) => void;
  extra?: { label: string; title?: string };
}

export function QuestionCard({ q, chosen, ...a }: { q: Q; chosen?: string | null } & Answering) {
  if (q.parts?.length) return <QuestionSet q={{ ...q, parts: q.parts }} {...a} />;
  return <SingleQuestion q={q} chosen={chosen} {...a} />;
}

function Extra({ extra, on, set, className }: { extra?: Answering["extra"]; on: boolean; set: (v: boolean) => void; className?: string }) {
  return extra ? <label className={cn("flex items-center gap-1.5 text-xs text-muted-foreground", className)} title={extra.title}>
    <input type="checkbox" checked={on} onChange={(e) => set(e.target.checked)} className="size-3.5 accent-primary" /> {extra.label}</label> : null;
}

function SingleQuestion({ q, chosen, onChoose, extra }: { q: Q; chosen?: string | null } & Answering) {
  const p = pool(), { lead, options, rec, tail } = questionParts(q);
  const [again, setAgain] = useState(false);
  return (
    <div className="mt-1 grid gap-2">{lead && <div className="grid gap-1.5 [&_ol]:list-decimal [&_ol]:pl-5 [&_ul]:list-disc [&_ul]:pl-5">{p.md(lead)}</div>}
      {options.length > 0 && <div className="grid gap-1.5">{options.map((o) => { const isRec = o.key === rec, isChosen = o.key === chosen, faded = !!chosen && !isChosen;
        return <div key={o.key} className={cn("grid grid-cols-[1.5rem_1fr_auto] items-start gap-2.5 rounded-lg border bg-card px-2.5 py-2", isRec && !chosen && "border-asking/60 ring-1 ring-asking/40", isChosen && "border-primary ring-1 ring-primary", faded && "opacity-50")}>
          <span className={cn("grid size-6 place-items-center rounded-full bg-muted text-xs font-semibold", isRec && !chosen && "bg-asking text-white", isChosen && "bg-primary text-primary-foreground")}>{o.key}</span>
          <div className="pt-0.5 text-sm leading-snug">{p.rich(o.text)}{isChosen ? <span className="ml-1.5 text-xs font-medium text-primary">your choice</span> : isRec ? <span className={cn("ml-1.5 text-xs font-medium", chosen ? "text-muted-foreground" : "text-asking")}>recommended</span> : null}</div>
          {onChoose && <SmallButton type="button" variant={isRec ? "default" : "outline"} onClick={() => onChoose(o.key, o.text, again)}>Choose {o.key}</SmallButton>}</div>; })}</div>}
      {onChoose && options.length > 0 && <Extra extra={extra} on={again} set={setAgain} />}
      {tail && <div className="text-sm text-muted-foreground">{p.rich(tail)}</div>}</div>
  );
}

function QuestionSet({ q, onAnswers, extra }: { q: Q & { parts: QPart[] } } & Answering) {
  const p = pool(), parts = q.parts.map((x) => ({ text: x.text, options: questionParts(x).options }));
  const [picks, setPicks] = useState<(string | null)[]>(() => q.parts.map((x) => x.recommend || null));
  const [own, setOwn] = useState<string[]>(() => q.parts.map(() => ""));
  const [again, setAgain] = useState(false);
  const answers = parts.map((x, i) => own[i].trim() || (picks[i] ? `(${picks[i]}) ${x.options.find((o) => o.key === picks[i])?.text}` : ""));
  const missing = answers.filter((x) => !x).length;
  const put = <T,>(xs: T[], i: number, x: T) => xs.map((y, j) => j === i ? x : y);
  return (
    <div className="mt-1 grid gap-2.5">{q.text && <div className="grid gap-1.5 [&_ol]:list-decimal [&_ol]:pl-5 [&_ul]:list-disc [&_ul]:pl-5">{p.md(q.text)}</div>}
      {parts.map((x, i) => <section key={i} className="grid min-w-0 gap-2 border-t pt-3">
        <div className="grid grid-cols-[1.25rem_minmax(0,1fr)] gap-1 text-sm leading-relaxed">
          <b>{i + 1}.</b><div className="max-w-prose break-words [&_li+li]:mt-2 [&_ol]:list-decimal [&_ol]:pl-5 [&_ul]:list-disc [&_ul]:pl-5">{p.md(x.text)}</div>
        </div>
        <div className="grid gap-1 pl-5">{x.options.map((o) => { const on = !own[i].trim() && picks[i] === o.key, isRec = o.key === q.parts[i].recommend;
          return <button key={o.key} type="button" disabled={!onAnswers} aria-pressed={on} onClick={() => { setPicks(put(picks, i, o.key)); setOwn(put(own, i, "")); }}
            className={cn("grid grid-cols-[1.5rem_1fr] items-start gap-2 rounded-lg border bg-card px-2.5 py-1.5 text-left disabled:cursor-default", onAnswers && "hover:border-foreground/40", on && "border-primary ring-1 ring-primary")}>
            <span className={cn("grid size-6 place-items-center rounded-full bg-muted text-xs font-semibold", on && "bg-primary text-primary-foreground")}>{o.key}</span>
            <span className="pt-0.5 text-sm leading-snug">{p.rich(o.text)}{isRec && <span className="ml-1.5 text-xs font-medium text-asking">recommended</span>}</span></button>; })}
          {onAnswers && <Input value={own[i]} onChange={(e) => setOwn(put(own, i, e.target.value))} placeholder={x.options.length ? "Or your own answer" : "Your answer"} className="h-8 bg-card text-sm" />}</div>
      </section>)}
      {onAnswers && <div className="flex flex-wrap items-center gap-3">
        <SmallButton type="button" disabled={missing > 0} onClick={() => onAnswers(answers, again)}>{`Send the ${parts.length} answers`}</SmallButton>
        {missing > 0 && <span className="text-xs text-muted-foreground">{missing} still to answer</span>}
        <Extra extra={extra} on={again} set={setAgain} className="ml-auto" /></div>}
    </div>
  );
}
