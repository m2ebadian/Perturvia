import type { Agent, CreateAgentRequest } from "@/features/agents/types";
import { ApiError } from "@/lib/api/api-error";
import { API_URL } from "@/lib/api/config";

// Server only: without a NEXT_PUBLIC_ prefix, Next.js keeps this variable out of the
// browser. Read on each call, so a missing key only breaks writes, not the whole site.
function getWebKey(): string {
  const key = process.env.PERTURVIA_WEB_KEY?.trim() ?? "";
  // The whole key is checked, because fetch can repeat a header it rejects in its
  // error message, which would put the key in the logs.
  if (!/^pvk_[A-Za-z0-9_-]+$/.test(key)) {
    throw new Error("PERTURVIA_WEB_KEY must be set to a service key that starts with pvk_");
  }
  return key;
}

export async function getAgents(): Promise<Agent[]> {
  const response = await fetch(`${API_URL}/agents`);
  if (!response.ok) {
    throw new Error(`Failed to fetch agents: ${response.status}`);
  }
  const agents = await response.json();

  return agents;
}

export async function getAgent(agentId: string): Promise<Agent> {
  const response = await fetch(`${API_URL}/agents/${agentId}`);
  if (!response.ok) {
    throw new Error(`Failed to fetch agent: ${response.status}`);
  }
  const agent = await response.json();

  return agent;
}

export async function createAgent(data: CreateAgentRequest): Promise<Agent> {
  const response = await fetch(`${API_URL}/agents`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${getWebKey()}`,
    },
    body: JSON.stringify(data),
  });

  if (!response.ok) {
    let message = `Failed to create agent: ${response.status}`;

    if (response.status === 422) {
      try {
        const errorData = await response.json();
        const firstMessage = errorData.detail?.[0]?.msg;
        if (typeof firstMessage === "string") {
          message = firstMessage;
        }
      } catch {
        // Body wasn't JSON — keep the generic message
      }
    }

    throw new ApiError(message, response.status);
  }

  const agent = await response.json();

  return agent;
}
