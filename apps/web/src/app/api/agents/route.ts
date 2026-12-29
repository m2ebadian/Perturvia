import { createAgent } from "@/lib/api/agent";
import type { CreateAgentRequest } from "@/features/agents/types";
import { ApiError } from "@/lib/api/api-error";
import { SignInRequiredError } from "@/lib/api/request";
import { ApiUnavailableError } from "@/lib/api/user";
import { refuseOtherOrigins } from "@/lib/origin";

export async function POST(request: Request) {
  const refusal = refuseOtherOrigins(request);
  if (refusal !== null) {
    return refusal;
  }

  let data: CreateAgentRequest;

  try {
    data = await request.json();
  } catch {
    return Response.json({ error: "Request body must be valid JSON" }, { status: 400 });
  }

  try {
    const agent = await createAgent(data);
    return new Response(JSON.stringify(agent), {
      status: 201,
      headers: {
        "Content-Type": "application/json",
      },
    });
  } catch (error) {
    if (error instanceof SignInRequiredError) {
      return Response.json({ error: error.message }, { status: 401 });
    }
    if (error instanceof ApiUnavailableError) {
      // The reason is already in the server log.
      return Response.json({ error: "Perturvia isn't available right now" }, { status: 503 });
    }
    if (error instanceof ApiError) {
      return Response.json({ error: error.message }, { status: error.status });
    }

    console.error("Could not register an agent:", error);
    return Response.json({ error: "Internal server error" }, { status: 500 });
  }
}
