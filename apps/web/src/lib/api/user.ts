import { API_URL, getWebKey } from "@/lib/api/config";

/** The API refused the user: not invited, or disabled. */
export class InviteOnlyError extends Error {
  constructor() {
    super("Perturvia is invite-only for now");
    this.name = "InviteOnlyError";
  }
}

/** The API could not be reached, or rejected the website's own request. */
export class ApiUnavailableError extends Error {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "ApiUnavailableError";
  }
}

type RegisterUserRequest = {
  githubId: string;
  username: string;
};

type RegisteredUser = {
  id: string;
  displayName: string;
};

/** Create the user, or update their name, after GitHub confirmed who they are. */
export async function registerUser({
  githubId,
  username,
}: RegisterUserRequest): Promise<RegisteredUser> {
  const response = await postUser(githubId, username);
  if (response.status === 403) {
    throw new InviteOnlyError();
  }
  if (!response.ok) {
    console.error("The API refused to register a user:", response.status);
    throw new ApiUnavailableError(`Failed to register the user: ${response.status}`);
  }
  return parseUser(response);
}

async function postUser(githubId: string, username: string): Promise<Response> {
  try {
    return await fetch(`${API_URL}/v1/users`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${getWebKey()}`,
      },
      body: JSON.stringify({
        provider: "github",
        provider_user_id: githubId,
        display_name: username,
      }),
    });
  } catch (error) {
    // Either the API can't be reached or the web key is missing. The cause says which.
    throw new ApiUnavailableError("Could not send the user to the API", { cause: error });
  }
}

async function parseUser(response: Response): Promise<RegisteredUser> {
  let data;
  try {
    data = await response.json();
  } catch (error) {
    throw new ApiUnavailableError("The API's answer is not JSON", { cause: error });
  }
  // json() returns any, so TypeScript can't check the shape for us.
  if (typeof data?.id !== "string" || typeof data.display_name !== "string") {
    throw new ApiUnavailableError("The API's answer is not a user");
  }
  return { id: data.id, displayName: data.display_name };
}
