import { ApiError } from "@/lib/api/api-error";
import { SignInRequiredError } from "@/lib/api/request";
import { setRunVisibility } from "@/lib/api/trace";
import { ApiUnavailableError } from "@/lib/api/user";
import { refuseOtherOrigins } from "@/lib/origin";
import { isUuid } from "@/lib/uuid";

export async function POST(
  request: Request,
  { params }: RouteContext<"/api/runs/[runId]/visibility">,
) {
  const refusal = refuseOtherOrigins(request);
  if (refusal !== null) {
    return refusal;
  }

  const { runId } = await params;
  if (!isUuid(runId)) {
    return Response.json({ error: "Run not found" }, { status: 404 });
  }

  let isPublic: unknown;
  try {
    const data = await request.json();
    isPublic = data?.is_public;
  } catch {
    return Response.json({ error: "Request body must be valid JSON" }, { status: 400 });
  }
  if (typeof isPublic !== "boolean") {
    return Response.json({ error: "is_public must be true or false" }, { status: 400 });
  }

  try {
    await setRunVisibility(runId, isPublic);
    return Response.json({ is_public: isPublic });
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

    console.error("Could not change a run's visibility:", error);
    return Response.json({ error: "Internal server error" }, { status: 500 });
  }
}
