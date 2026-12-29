"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";

const GENERIC_ERROR = "Could not revoke the key. Please try again.";

interface RevokeKeyButtonProps {
  keyId: string;
  keyName: string;
}

/** Revokes a key, after the user confirms it. */
export function RevokeKeyButton({ keyId, keyName }: RevokeKeyButtonProps) {
  const router = useRouter();
  const [isOpen, setIsOpen] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function handleOpenChange(open: boolean) {
    setIsOpen(open);
    setError(null);
  }

  async function handleRevoke() {
    setIsSubmitting(true);
    setError(null);
    try {
      const response = await fetch(`/api/keys/${keyId}`, { method: "DELETE" });
      if (response.ok) {
        setIsOpen(false);
        // The server reads the list again, so it shows when the key was revoked.
        router.refresh();
      } else {
        const errorData = await response.json();
        setError(errorData.error || GENERIC_ERROR);
      }
    } catch {
      setError(GENERIC_ERROR);
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <AlertDialog open={isOpen} onOpenChange={handleOpenChange}>
      <AlertDialogTrigger render={<Button variant="destructive" size="sm" />}>
        Revoke
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Revoke this key?</AlertDialogTitle>
          <AlertDialogDescription className="wrap-anywhere">
            Agents that use &quot;{keyName}&quot; will stop working. This can&apos;t be undone.
          </AlertDialogDescription>
        </AlertDialogHeader>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={isSubmitting}>Cancel</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={handleRevoke} disabled={isSubmitting}>
            {isSubmitting ? "Revoking..." : "Revoke key"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
