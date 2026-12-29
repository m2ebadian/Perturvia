import "server-only";

export async function currentUser(): Promise<{ id: string; displayName: string } | null> {
  throw new Error("Not implemented");
}
