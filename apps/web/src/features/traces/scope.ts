import type { TraceScope } from "@/features/traces/types";

/**
 * Reads ?scope= from the runs page's URL. Anything unknown means "all", and so does
 * "mine" for an anonymous visitor, who has no runs of their own.
 */
export function parseScope(value: string | string[] | undefined, isSignedIn: boolean): TraceScope {
  if (value === "public" || (value === "mine" && isSignedIn)) {
    return value;
  }
  return "all";
}
