import type { Trace, TraceDetail, TraceScope } from "@/features/traces/types";
import { ApiError } from "@/lib/api/api-error";
import { fetchIfSignedIn, fetchSignedInOnly } from "@/lib/api/request";

export async function listTraces(params?: {
  scope?: TraceScope;
  agentId?: string;
  limit?: number;
}): Promise<Trace[]> {
  const query = new URLSearchParams();
  if (params?.scope !== undefined) {
    query.set("scope", params.scope);
  }
  if (params?.agentId !== undefined) {
    query.set("agent_id", params.agentId);
  }
  if (params?.limit !== undefined) {
    query.set("limit", String(params.limit));
  }

  const queryString = query.toString();
  const path = `/v1/traces${queryString ? `?${queryString}` : ""}`;

  const response = await fetchIfSignedIn(path, { cache: "no-store" });
  if (!response.ok) {
    throw new ApiError(`Failed to fetch traces: ${response.status}`, response.status);
  }
  const traces = await response.json();

  return traces;
}

export async function getTrace(traceId: string): Promise<TraceDetail | null> {
  const response = await fetchIfSignedIn(`/v1/traces/${encodeURIComponent(traceId)}`, {
    cache: "no-store",
  });
  if (response.status === 404) {
    return null;
  }
  if (!response.ok) {
    throw new ApiError(`Failed to fetch trace: ${response.status}`, response.status);
  }
  const trace = await response.json();

  return trace;
}

/** Make one of the signed-in user's runs public or private. */
export async function setRunVisibility(runId: string, isPublic: boolean): Promise<void> {
  const response = await fetchSignedInOnly(`/v1/runs/${encodeURIComponent(runId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ is_public: isPublic }),
  });
  if (response.status === 403) {
    throw new ApiError("Only admins can change a run's visibility", 403);
  }
  if (response.status === 404) {
    throw new ApiError("Run not found", 404);
  }
  if (!response.ok) {
    throw new ApiError(`Failed to change the visibility: ${response.status}`, response.status);
  }
}
