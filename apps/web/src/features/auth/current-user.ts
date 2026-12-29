import "server-only";

import { headers } from "next/headers";
import { auth } from "@/features/auth/auth";

type CurrentUser = {
  id: string;
  displayName: string;
};

/** The signed-in user, or null for an anonymous visitor. */
export async function currentUser(): Promise<CurrentUser | null> {
  const session = await auth.api.getSession({ headers: await headers() });
  if (session === null) {
    return null;
  }

  const { perturviaUserId, displayName } = session.session;
  // Sign-in always sets both. Without them we can't tell who this is, so treat the
  // visitor as anonymous.
  if (!perturviaUserId || !displayName) {
    return null;
  }
  return { id: perturviaUserId, displayName };
}
