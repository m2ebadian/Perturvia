import { ApiError } from "@/lib/api/api-error";
import { createKey } from "@/lib/api/key";
import { SignInRequiredError } from "@/lib/api/request";
import { ApiUnavailableError } from "@/lib/api/user";
import { refuseOtherOrigins } from "@/lib/origin";

export async function POST(request: Request) {
  const refusal = refuseOtherOrigins(request);
  if (refusal !== null) {
    return refusal;
  }

  let name: unknown;
  try {
    const data = await request.json();
    name = data?.name;
  } catch {
    return Response.json({ error: "Request body must be valid JSON" }, { status: 400 });
  }
  if (typeof name !== "string") {
    return Response.json({ error: "name must be text" }, { status: 400 });
  }

  try {
    const key = await createKey(name);
    // The key must not stay behind in a cache.
    return Response.json(key, { status: 201, headers: { "Cache-Control": "no-store" } });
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

    console.error("Could not create a key:", error);
    return Response.json({ error: "Internal server error" }, { status: 500 });
  }
}
