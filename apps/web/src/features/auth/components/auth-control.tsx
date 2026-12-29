"use client";

import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { authClient } from "@/features/auth/auth-client";

export function AuthControl() {
  const router = useRouter();
  const pathname = usePathname();
  const { data, isPending } = authClient.useSession();
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSignIn() {
    setIsSubmitting(true);
    setError(null);
    // On success the browser leaves for GitHub, so the button stays disabled.
    const result = await authClient.signIn.social({ provider: "github", callbackURL: pathname });
    if (result.error) {
      setError("Could not start sign-in. Please try again.");
      setIsSubmitting(false);
    }
  }

  async function handleSignOut() {
    setIsSubmitting(true);
    setError(null);
    const result = await authClient.signOut();
    if (result.error) {
      setError("Could not sign out. Please try again.");
    } else {
      // Server-rendered pages may show data that only the signed-in user can see.
      router.refresh();
    }
    setIsSubmitting(false);
  }

  if (isPending) {
    return null;
  }

  return (
    <div className="flex items-center gap-3">
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {data ? (
        <>
          <span className="text-sm text-muted-foreground">{data.session.displayName}</span>
          <Button variant="outline" onClick={handleSignOut} disabled={isSubmitting}>
            Sign out
          </Button>
        </>
      ) : (
        <Button onClick={handleSignIn} disabled={isSubmitting}>
          Sign in with GitHub
        </Button>
      )}
    </div>
  );
}
