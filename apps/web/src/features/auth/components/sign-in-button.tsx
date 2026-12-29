"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { authClient } from "@/features/auth/auth-client";

/** Starts GitHub sign-in, then returns to the current page, with its query (such as ?scope=). */
export function SignInButton() {
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSignIn() {
    setIsSubmitting(true);
    setError(null);
    const callbackURL = window.location.pathname + window.location.search;
    // On success the browser leaves for GitHub, so the button stays disabled.
    const result = await authClient.signIn.social({ provider: "github", callbackURL });
    if (result.error) {
      setError("Could not start sign-in. Please try again.");
      setIsSubmitting(false);
    }
  }

  return (
    <div className="flex items-center gap-3">
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <Button onClick={handleSignIn} disabled={isSubmitting}>
        Sign in with GitHub
      </Button>
    </div>
  );
}
