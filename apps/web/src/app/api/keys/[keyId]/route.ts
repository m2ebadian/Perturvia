import { ApiError } from "@/lib/api/api-error";
import { revokeKey } from "@/lib/api/key";
import { SignInRequiredError } from "@/lib/api/request";
import { ApiUnavailableError } from "@/lib/api/user";
import { refuseOtherOrigins } from "@/lib/origin";
import { isUuid } from "@/lib/uuid";

export async function DELETE(request: Request, { params }: RouteContext<"/api/keys/[keyId]">) {
  const refusal = refuseOtherOrigins(request);
  if (refusal !== null) {
    return refusal;
  }

  const { keyId } = await params;
  if (!isUuid(keyId)) {
    return Response.json({ error: "Key not found" }, { status: 404 });
  }

  try {
    await revokeKey(keyId);
    return new Response(null, { status: 204 });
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

    console.error("Could not revoke a key:", error);
    return Response.json({ error: "Internal server error" }, { status: 500 });
  }
}
