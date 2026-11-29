// The call a thread shows its permission on, inline on that call's row: what waits on you below the thread then leaves
// that permission out.
import { createContext } from "react";

export const InlinePermission = createContext<string | null>(null);
