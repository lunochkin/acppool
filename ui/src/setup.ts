// What a board gives these components, once at its start (setupPool): how an action on a worker is sent and whether one
// is under way, the workers, how text is drawn, and its own states. Read at each draw, so a board with a global store
// passes getters.
import type { ReactNode } from "react";
import type { Job, Question, Worker } from "./types.js";

export interface State { word: string; says: string; tone: string }

export interface PoolSetup {
  // an action on a worker (give, answer, permit, continue, takeback, compact, ...), sent to the board's own route;
  // msg is what to say once it is done. True once it is done
  act: (worker: string, action: string, arg?: string, msg?: string) => Promise<boolean>;
  // whether that action on that worker is under way: a hook
  usePending: (worker: string, action: string) => boolean;
  // a piece of the board's work given to a worker: its job now when it is free, else queued; act(worker, "give", the
  // item as JSON) when not given
  give?: (worker: string, item: { kind: string; name: string; note?: string }, msg: string) => Promise<boolean>;
  workers: () => Worker[];
  md?: (text: string) => ReactNode;  // markdown, a block
  inline?: (text: string) => ReactNode;  // a line of text
  rich?: (text: string) => ReactNode;  // an agent's text, its file names linked; inline when not given
  jobTitle?: (job: Job) => string;
  hue?: (name: string) => number;  // a worker's own colour, 0-360
  autoCompact?: () => number;  // percent of its context past which a worker is compacted between jobs; 0 never
  states?: Record<string, State>;  // the board's states beside the pool's, or the pool's worded its way
  // a file attached to a message, uploaded to the board: the line the message carries for it (a link the supervisor
  // sends as an image, say); no attaching when not given. accept: the files it takes, "*" when not given
  upload?: (file: File) => Promise<string>;
  accept?: string;
  // what a worker waiting on a run is asked by "Status and time left": a board whose agents have a tool to report
  // with names it here
  runStatus?: string;
  // code highlighted, a node per line (a hook: shiki, say); plain lines when not given
  useHighlight?: (code: string, lang: string) => ReactNode[];
}

const RUN_STATUS = "Where does your run stand? Without stopping it, say in full what is done, what runs now and what is left, with the time you expect each part to finish and the whole run to end. Then call `wait` again on the same process and end your turn.";

let current: PoolSetup | null = null;

export function setupPool(s: PoolSetup) { current = s; }

// code as highlighted lines: the board's hook, or the plain lines
export function useHighlight(code: string, lang: string): ReactNode[] {
  if (!current) throw new Error("acppool/ui: call setupPool first");
  return current.useHighlight ? current.useHighlight(code, lang) : code.replace(/\n$/, "").split("\n");
}

// whether an action on a worker is under way: the board's hook, called the same way on every draw
export function usePending(worker: string, action: string): boolean {
  if (!current) throw new Error("acppool/ui: call setupPool first");
  return current.usePending(worker, action);
}

export function pool(): Required<PoolSetup> {
  if (!current) throw new Error("acppool/ui: call setupPool first");
  return {
    md: (t) => t, inline: (t) => t, jobTitle: (j) => j.name, hue: () => 210, autoCompact: () => 0, states: {}, runStatus: RUN_STATUS,
    give: (worker, item, msg) => current!.act(worker, "give", JSON.stringify(item), msg),
    ...current, rich: current.rich || current.inline || ((t) => t),
  } as Required<PoolSetup>;
}


export function answerQuestion(worker: string, question: Question, text: string, msg: string) {
  return pool().act(worker, "answer", JSON.stringify({ question_id: question.id || question.at, text }), msg);
}
