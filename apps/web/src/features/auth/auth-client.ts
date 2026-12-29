import { inferAdditionalFields } from "better-auth/client/plugins";
import { createAuthClient } from "better-auth/react";
import type { auth } from "@/features/auth/auth";

export const authClient = createAuthClient({
  // Only adds types, so the session's displayName is known here.
  plugins: [inferAdditionalFields<typeof auth>()],
});
