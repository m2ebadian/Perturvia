import "server-only";

import { currentUser } from "@/features/auth/current-user";
import { API_URL, getWebKey } from "@/lib/api/config";
import { ApiUnavailableError } from "@/lib/api/user";

/** The call needs a signed-in user, and the visitor is anonymous. */
export class SignInRequiredError extends Error {
  constructor() {
    super("You need to sign in first");
    this.name = "SignInRequiredError";
  }
}

/** Call the API without adding a user. Throws an ApiUnavailableError if it can't be reached. */
export async function fetchFromApi(path: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(`${API_URL}${path}`, init);
  } catch (error) {
    console.error(`The API can't be reached for ${path}:`, error);
    throw new ApiUnavailableError("The API can't be reached", { cause: error });
  }
}

/** Call the API for the signed-in user, or anonymously (without the web key) if there is none. */
export async function fetchIfSignedIn(path: string, init?: RequestInit): Promise<Response> {
  const user = await currentUser();
  if (user === null) {
    return fetchFromApi(path, init);
  }
  return fetchAsUser(user.id, path, init);
}

/** Call the API for the signed-in user, or throw a SignInRequiredError if there is none. */
export async function fetchSignedInOnly(path: string, init?: RequestInit): Promise<Response> {
  const user = await currentUser();
  if (user === null) {
    throw new SignInRequiredError();
  }
  return fetchAsUser(user.id, path, init);
}

// Not exported, so the web key is never sent without a user from currentUser().
async function fetchAsUser(userId: string, path: string, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers);
  headers.set("Authorization", `Bearer ${readWebKey()}`);
  headers.set("X-Perturvia-User-Id", userId);

  const response = await fetchFromApi(path, { ...init, headers });
  if (response.status === 401) {
    // The website's key is at fault, not the visitor, so they must not see a 401.
    console.error(`The API rejected the web key (401) for ${path}:`, await response.text());
    throw new ApiUnavailableError("The API rejected the web key");
  }
  return response;
}

function readWebKey(): string {
  try {
    return getWebKey();
  } catch (error) {
    console.error("The web key can't be used:", error);
    throw new ApiUnavailableError("The web key can't be used", { cause: error });
  }
}
