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

export async function registerUser(request: RegisterUserRequest): Promise<{
  id: string;
  displayName: string;
}> {
  throw new Error("Not implemented");
}
