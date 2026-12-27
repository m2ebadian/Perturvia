import type { TraceStatus } from "@/features/traces/types";

type BadgeVariant = "outline" | "secondary" | "destructive" | "muted";

/** How each status looks. Red only when the agent itself failed. */
export const statusVariant: Record<TraceStatus, BadgeVariant> = {
  pending: "outline",
  running: "outline",
  completed: "secondary",
  failed: "destructive",
  no_report: "destructive",
  // The run timed out before an agent used it, so it's muted rather than red.
  expired: "muted",
};

/** What each status is called on the page. */
export const statusLabel: Record<TraceStatus, string> = {
  pending: "Pending",
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  no_report: "No report",
  expired: "Expired",
};
