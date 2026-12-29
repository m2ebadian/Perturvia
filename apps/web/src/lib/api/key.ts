import type { ApiKey, CreatedApiKey } from "@/features/keys/types";
import { ApiError } from "@/lib/api/api-error";
import { fetchSignedInOnly } from "@/lib/api/request";

/** The signed-in user's keys, newest first, including the revoked ones. */
export async function listKeys(): Promise<ApiKey[]> {
  const response = await fetchSignedInOnly("/v1/keys", { cache: "no-store" });
  if (!response.ok) {
    throw new ApiError(`Failed to fetch keys: ${response.status}`, response.status);
  }
  return response.json();
}

/** Create a key for the signed-in user. */
export async function createKey(name: string): Promise<CreatedApiKey> {
  const response = await fetchSignedInOnly("/v1/keys", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
    cache: "no-store",
  });
  if (response.status === 409) {
    throw new ApiError("You already have 10 active keys. Revoke one first.", 409);
  }
  if (response.status === 422) {
    throw new ApiError(await readValidationMessage(response), 422);
  }
  if (!response.ok) {
    throw new ApiError(`Failed to create the key: ${response.status}`, response.status);
  }

  try {
    return await response.json();
  } catch {
    // The parser's error can quote the body, which would put the key in the logs.
    throw new Error("The API's answer to creating a key is not JSON");
  }
}

/** Revoke one of the signed-in user's keys. */
export async function revokeKey(keyId: string): Promise<void> {
  const response = await fetchSignedInOnly(`/v1/keys/${encodeURIComponent(keyId)}`, {
    method: "DELETE",
  });
  if (response.status === 404) {
    throw new ApiError("Key not found", 404);
  }
  if (!response.ok) {
    throw new ApiError(`Failed to revoke the key: ${response.status}`, response.status);
  }
}

/** The first message of a 422 from the API, or a generic one if there is none. */
async function readValidationMessage(response: Response): Promise<string> {
  try {
    const data = await response.json();
    const message = data.detail?.[0]?.msg;
    if (typeof message === "string") {
      return message;
    }
  } catch {
    // The body wasn't JSON, so use the generic message.
  }
  return "The key's name is not valid";
}
