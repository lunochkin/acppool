// The few primitives these components draw with, on the board's shadcn Button: a notice in a tone, a warning, a
// small button. The tones are the board's colours: doing, asking, queued, warn, ready (see ui/README.md).
import type { ComponentProps, ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { clock, stamp } from "./time.js";

// a notice set off from the content around it, in a tone: all is well (ok), it needs you (asking), it waits (queued)
const CALLOUT = { ok: "border-doing/30 bg-doing/5", asking: "border-asking/30 bg-asking/5", queued: "border-queued/40 bg-queued/5" } as const;
export const Callout = ({ tone: t, children, className }: { tone: keyof typeof CALLOUT; children: ReactNode; className?: string }) =>
  <div className={cn("rounded-lg border px-4 py-3 text-sm", CALLOUT[t], className)}>{children}</div>;

// what needs your attention, in its colour: a warning, a deadline, something gone; strong for its headline
export const Warn = ({ children, strong, as: Tag = "span", className, title }: { children: ReactNode; strong?: boolean; as?: "span" | "p" | "div"; className?: string; title?: string }) =>
  <Tag title={title} className={cn("text-asking", strong && "font-semibold", className)}>{children}</Tag>;

export const SmallButton = ({ className, variant = "outline", ...p }: ComponentProps<typeof Button>) =>
  <Button size="sm" variant={variant} {...p} className={cn("h-7 px-2.5 text-xs", variant === "outline" && "bg-card", className)} />;

// a time of day, its full date on hover
// a time of day, its full date on hover; a step's time is its time of day alone (its turn keeps the date)
export const Clock = ({ at, className }: { at: string; className?: string }) => /^\d\d:\d\d/.test(at)
  ? <span className={cn("tabular-nums", className)}>{at.slice(0, 5)}</span>
  : <span className={cn("cursor-help tabular-nums", className)} title={stamp(at)}>{clock(at)}</span>;
