// shadcn's Input
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

function Input({ className, ...props }: ComponentProps<"input">) {
  return <input data-slot="input" className={cn("h-9 w-full min-w-0 rounded-md border bg-background px-3 py-1 text-sm outline-none placeholder:text-muted-foreground focus-visible:ring-3 focus-visible:ring-ring/50", className)} {...props} />;
}

export { Input };
