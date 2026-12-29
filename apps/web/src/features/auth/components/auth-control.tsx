"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { authClient } from "@/features/auth/auth-client";
import { SignInButton } from "@/features/auth/components/sign-in-button";

interface AuthControlProps {
  /** The signed-in user's name, or null for an anonymous visitor. */
  displayName: string | null;
}

export function AuthControl({ displayName }: AuthControlProps) {
  const router = useRouter();
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSignOut() {
    setIsSubmitting(true);
    setError(null);
    const result = await authClient.signOut();
    if (result.error) {
      setError("Could not sign out. Please try again.");
    } else {
      // The server reads the user again, for the header and for pages with private data.
      router.refresh();
    }
    setIsSubmitting(false);
  }

  if (displayName === null) {
    return <SignInButton />;
  }

  return (
    <div className="flex items-center gap-3">
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <span className="text-sm text-muted-foreground">{displayName}</span>
      <Button variant="outline" onClick={handleSignOut} disabled={isSubmitting}>
        Sign out
      </Button>
    </div>
  );
}
