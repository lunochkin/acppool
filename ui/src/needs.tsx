// What waits on you from a worker: at the end of its timeline (NeedsYou), and as a row in a board's list of them
// (NeedRow): a permission, a question, its reply, a stopped job, a run, an agent down. A board adds its own (extra),
// answers its own way (onChoose, question) and says where a worker's page is (onOpen).
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { answerQuestion, pool, usePending } from "./setup.js";
import { questionParts } from "./text.js";
import { Callout, SmallButton, Warn } from "./kit.js";
import { ago } from "./time.js";
import { QuestionCard } from "./question.js";
import { Cleared, Down, PermissionAsk, Running, Stopped } from "./worker.js";
import type { Worker } from "./types.js";

// an answer as the board sends it by default: the option's letter and its text
const answer = (w: Worker, key: string, text: string) => answerQuestion(w.name, w.question!, `(${key}) ${text}`, `Chose ${key} for ${w.name}`);

// whether a worker waits on you, or on its run
export const waits = (w: Worker) => (w.status === "asking" && !!w.question) || ["approve", "stopped", "running", "cleared", "failed", "gone"].includes(w.status)
  || (w.status === "replied" && !!w.waiting);

export function NeedsYou({ w, extra, question }: { w: Worker; extra?: ReactNode; question?: ReactNode }) {
  const asking = w.status === "asking" && w.question;
  if (!waits(w) && !extra) return null;
  return <div className="mt-1"><div className="grid gap-2">
    <Down w={w} /><PermissionAsk w={w} /><Stopped w={w} /><Cleared w={w} /><Running w={w} />{extra}
    {asking && <Callout tone="asking" className="grid gap-1 px-3.5 py-2.5"><Warn strong>{w.name} asks you</Warn>
      {question ?? <QuestionCard key={asking.id || asking.at} q={asking} onChoose={(k, t) => void answer(w, k, t)}
        onAnswers={(answers) => void answerQuestion(w.name, w.question!, answers.map((text, i) => `${i + 1}. ${text}`).join("\n"), `Answered ${w.name}`)} />}
      <span className="text-xs text-muted-foreground">Choose, or write your own answer below; with a choice, what you write is added as a note.</span></Callout>}</div></div>;
}

export interface Need { kind: string; text: ReactNode; actions?: ReactNode }

// one worker that waits on you, in a list of them: who and what on the left, the question or the request, its answers
export function NeedRow({ w, extra, onChoose, onOpen, said, who, job }: {
  w: Worker; extra?: Need | null; onChoose?: (key: string, text: string, questionId: string) => void; onOpen: (name: string) => void; said?: string; who?: ReactNode;
  job?: (j: NonNullable<Worker["job"]>) => ReactNode;  // the job it is on, under what waits: its title (jobTitle) else
}) {
  const p = pool(), permitting = usePending(w.name, "permit"), going = usePending(w.name, "continue"), answering = usePending(w.name, "answer");
  const busy = permitting || going || answering;
  const perm = w.status === "approve" ? w.live?.permission : null, q = w.status === "asking" ? w.question : null, qp = q && questionParts(q);
  const choose = onChoose || ((k: string, t: string) => void answer(w, k, t));
  const need: Need | null = perm ? { kind: "Permission", text: <code className="text-xs">{perm.tool || "a tool"}</code>,
      actions: perm.options.map((o) => <SmallButton key={o.id} disabled={busy} variant={o.kind?.startsWith("reject") ? "outline" : "default"} onClick={() => p.act(w.name, "permit", o.id, `${w.name}: ${o.name || o.id}`)}>{o.name || o.id}</SmallButton>) }
    : q && qp ? { kind: q.parts?.length ? `${q.parts.length} questions` : "Question", text: p.rich(qp.lead || q.text || q.parts?.[0]?.text || ""),
      actions: qp.options.map((o) => <SmallButton key={o.key} className="max-w-full" variant={o.key === qp.rec ? "default" : "outline"} title={o.text} onClick={() => choose(o.key, o.text, q.id || q.at)}>
        <span className="min-w-0 max-w-[24rem] truncate">{o.key}. {p.inline(o.text)}{o.key === qp.rec ? " (recommended)" : ""}</span></SmallButton>) }
    : w.status === "replied" ? { kind: "Your turn", text: p.rich(said || "Its reply is in its chat.") }
    : w.status === "stopped" ? { kind: "Stopped", text: w.live?.turn?.error || <>Its turn ended with {w.job ? <b>{p.inline(p.jobTitle(w.job))}</b> : "its job"} still open.</>,
      actions: <SmallButton disabled={busy} onClick={() => p.act(w.name, "continue", "", `${w.name} carries on`)}>Continue</SmallButton> }
    : w.status === "failed" ? { kind: "Failed", text: <>Its agent failed: {w.live?.error || "it does not start"}.</> }
    : w.status === "gone" ? { kind: "Gone", text: <>Its agent is not running.{w.job ? " Its job is unfinished: give it to another worker." : ""}</> }
    : extra || null;
  if (!need) return null;
  const purple = w.status === "stopped", blue = w.status === "replied";
  // narrow, who and what sit on one line above the question, so its answers get the card's whole width
  return <div className="@container"><div className={cn("grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-2 rounded-lg border border-l-[3px] bg-card px-4 py-2.5 text-ui @max-xl:grid-cols-1", purple ? "border-l-queued" : blue ? "border-l-ready" : "border-l-asking")}>
    <div className="row-span-2 @max-xl:row-span-1 @max-xl:flex @max-xl:items-baseline @max-xl:gap-2"><button className="font-semibold hover:underline" style={who ? undefined : { color: `hsl(${p.hue(w.name)} 55% 42%)` }} onClick={() => onOpen(w.name)}>{who ?? w.name}</button>
      <div className={cn("text-xs font-medium", purple ? "text-queued" : blue ? "text-ready" : "text-asking")}>{need.kind}{q ? <>, <span title={q.at}>{ago(q.at)}</span></> : null}</div></div>
    <div className="min-w-0"><div className="line-clamp-3 leading-snug">{need.text}</div>{w.job && <div className="mt-0.5 text-xs text-muted-foreground">{job ? job(w.job) : <>on {p.inline(p.jobTitle(w.job))}</>}</div>}</div>
    <div className="flex min-w-0 flex-wrap items-center gap-1.5 [&_.bg-primary_code]:bg-primary-foreground/20 [&_.bg-primary_code]:text-current">{need.actions}
      <SmallButton variant="ghost" className="ml-auto" onClick={() => onOpen(w.name)}>Open →</SmallButton></div></div></div>;
}
