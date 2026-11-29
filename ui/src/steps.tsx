// A turn of a worker's session, on shadcn's Trace and Code Block (in prims/; highlighted by the board's hook, if any): what it says and thinks, its plan, and each
// tool call as one collapsible step with its input, output and diffs.
import { ClipboardList, FilePen, FileText, Globe, ListTodo, Search, Sparkles, Terminal, Wrench, type LucideIcon } from "lucide-react";
import { Trace, TraceCollapsible, TraceCollapsibleContent, TraceCollapsibleTrigger, TraceDescription, TraceIcon, TraceLine, TraceTitle } from "./prims/trace.js";
import { CodeBlock, CodeBlockActions, CodeBlockContent, CodeBlockCopyButton, CodeBlockHeader, CodeBlockLine, CodeBlockTitle } from "./prims/code-block.js";
import { cn } from "@/lib/utils";
import { pool, useHighlight } from "./setup.js";
import type { Step } from "./types.js";

const ICON: Record<string, LucideIcon> = { Bash: Terminal, execute: Terminal, Read: FileText, read: FileText, Edit: FilePen, Write: FilePen, MultiEdit: FilePen, edit: FilePen,
  Grep: Search, Glob: Search, search: Search, WebFetch: Globe, WebSearch: Globe, fetch: Globe, TodoWrite: ListTodo, plan: ClipboardList, ToolSearch: Search };
const LANG: Record<string, string> = { py: "python", ts: "typescript", tsx: "tsx", js: "javascript", jsx: "jsx", json: "json", md: "markdown", css: "css", html: "html",
  sql: "sql", yaml: "yaml", yml: "yaml", toml: "yaml", sh: "bash" };
// a path inside the worker's folder, from there
const short = (path: string | null | undefined, cwd?: string) => path && cwd && path.startsWith(cwd + "/") ? path.slice(cwd.length + 1) : path || "";
const langOf = (path?: string | null) => LANG[(path || "").split(".").pop() || ""] || "text";

function Code({ value, lang = "text", title }: { value: string; lang?: string; title?: string }) {
  const lines = useHighlight(value, lang);
  return <CodeBlock size="sm" className="bg-card">
    <CodeBlockHeader><CodeBlockTitle>{title}</CodeBlockTitle><CodeBlockActions><CodeBlockCopyButton value={value} /></CodeBlockActions></CodeBlockHeader>
    <CodeBlockContent className="max-h-80">{lines.map((l, i) => <CodeBlockLine key={i}>{l}</CodeBlockLine>)}</CodeBlockContent></CodeBlock>;
}

// an edit as the lines it took out and the lines it put in
function Diff({ d, cwd }: { d: NonNullable<Step["diffs"]>[number]; cwd?: string }) {
  const old = d.old ? d.old.replace(/\n$/, "").split("\n") : [], now = d.new.replace(/\n$/, "").split("\n");
  return <CodeBlock size="sm" className="bg-card">
    <CodeBlockHeader><CodeBlockTitle className="font-mono">{short(d.path, cwd)}</CodeBlockTitle><CodeBlockActions><CodeBlockCopyButton value={d.new} /></CodeBlockActions></CodeBlockHeader>
    <CodeBlockContent className="max-h-96">{old.map((l, i) => <CodeBlockLine key={`o${i}`} variant="removed">{l}</CodeBlockLine>)}
      {now.map((l, i) => <CodeBlockLine key={`n${i}`} variant={d.old ? "added" : "default"}>{l}</CodeBlockLine>)}</CodeBlockContent></CodeBlock>;
}

// a tool's input: a shell command as itself, a file's content highlighted by its kind, anything else as JSON
function Input({ x }: { x: Step }) {
  const i = (x.input && typeof x.input === "object" ? x.input : {}) as Record<string, unknown>;
  if (typeof i.command === "string") return <Code value={i.command} lang="bash" title="command" />;
  if (typeof i.content === "string") return <Code value={i.content} lang={langOf(i.file_path as string)} title={String(i.file_path || "content")} />;
  if (x.diffs?.length) return null;  // the diffs say it better
  const rest = Object.entries(i).filter(([, v]) => v !== undefined && v !== "");
  return rest.length ? <Code value={JSON.stringify(Object.fromEntries(rest), null, 2)} lang="json" title="input" /> : null;
}

// an MCP tool, `mcp__<server>__<tool>`: its tool and the subject its input names, under its server
function mcpTitle(x: Step) {
  const [, server, tool] = (x.name || "").split("__"), i = (x.input || {}) as Record<string, unknown>;
  const subject = String(i.slug || i.target || i.question || i.path || "").split("\n")[0];
  return { server, title: `${tool}${subject ? ` ${subject.length > 90 ? subject.slice(0, 90) + "…" : subject}` : ""}` };
}

function ToolStep({ x, cwd }: { x: Step; cwd?: string }) {
  if (x.name?.startsWith("mcp__")) { const m = mcpTitle(x); x = { ...x, title: m.title, name: m.server }; }
  const Icon = ICON[x.name || ""] || Wrench, status = x.status === "failed" ? "error" : x.status === "running" ? "running" : undefined;
  const output = (x.output || "").trim();
  return <TraceCollapsible>
    <TraceCollapsibleTrigger><TraceLine status={status}><TraceIcon><Icon /></TraceIcon>
      <TraceTitle className="font-mono text-xs text-foreground/80">{cwd ? (x.title || x.name || "").replaceAll(cwd + "/", "") : x.title || x.name}</TraceTitle>
      <TraceDescription className="text-2xs">{x.name}{x.diffs?.length ? `, ${x.diffs.length} edit${x.diffs.length > 1 ? "s" : ""}` : ""} · {x.at}</TraceDescription></TraceLine></TraceCollapsibleTrigger>
    <TraceCollapsibleContent className="grid gap-2"><Input x={x} />{x.diffs?.map((d, i) => <Diff key={i} d={d} cwd={cwd} />)}
      {output && <Code value={output} title={x.status === "failed" ? "failed" : "output"} />}
      {x.status === "running" && <span className="text-xs">running…</span>}</TraceCollapsibleContent></TraceCollapsible>;
}

function Item({ x, cwd }: { x: Step; cwd?: string }) {
  if (x.kind === "tool") return <ToolStep x={x} cwd={cwd} />;
  if (x.kind === "thought") return <TraceCollapsible>
    <TraceCollapsibleTrigger><TraceLine><TraceIcon><Sparkles /></TraceIcon><TraceTitle>Thinking</TraceTitle><TraceDescription className="text-2xs">{x.at}</TraceDescription></TraceLine></TraceCollapsibleTrigger>
    <TraceCollapsibleContent className="text-xs whitespace-pre-wrap">{x.text}</TraceCollapsibleContent></TraceCollapsible>;
  if (x.kind === "plan") return <div className="grid gap-0.5 rounded-md border bg-card px-3 py-2 text-xs"><span className="text-xs font-medium text-muted-foreground">Its plan, {x.at}</span>
    {(x.entries || []).map((e, i) => <span key={i} className={cn("flex gap-2", e.status === "completed" && "text-muted-foreground line-through")}>
      <span className="w-3 text-center">{e.status === "completed" ? "✓" : e.status === "in_progress" ? "›" : "·"}</span>{e.content}</span>)}</div>;
  if (x.kind === "sys") return <div className="text-center text-2xs text-muted-foreground">{x.text}, {x.at}</div>;
  return <div className="min-w-0 text-ui leading-normal">{pool().md(x.text)}</div>;
}

// a turn's steps, on the Trace
export const Steps = ({ steps, cwd }: { steps: Step[]; cwd?: string }) =>
  <Trace className="gap-2.5">{steps.map((x, i) => <Item key={`${x.at}-${i}`} x={x} cwd={cwd} />)}</Trace>;

// one step alone, on the Trace: a tool call drawn where a thread lists each call by itself
export const OneStep = ({ step, cwd }: { step: Step; cwd?: string }) => <Trace><Item x={step} cwd={cwd} /></Trace>;
