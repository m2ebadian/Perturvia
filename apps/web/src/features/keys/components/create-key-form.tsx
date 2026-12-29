"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NewKeyCard } from "@/features/keys/components/new-key-card";
import type { CreatedApiKey } from "@/features/keys/types";

const GENERIC_ERROR = "Could not create the key. Please try again.";

/** Creates a key and shows it once. */
export function CreateKeyForm() {
  const router = useRouter();
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Only kept in memory, so the key is gone when the user leaves the page.
  const [newKey, setNewKey] = useState<CreatedApiKey | null>(null);

  async function handleSubmit(event: React.SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    // React clears event.currentTarget once this function waits for something.
    const form = event.currentTarget;
    const name = new FormData(form).get("name");

    setIsSubmitting(true);
    setError(null);
    try {
      const response = await fetch("/api/keys", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      if (response.ok) {
        setNewKey(await response.json());
        form.reset();
        // The server reads the list again, so it includes the new key.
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
    <section className="mb-8 space-y-4">
      <form onSubmit={handleSubmit} className="max-w-md space-y-2">
        <Label htmlFor="name">Name</Label>
        <div className="flex gap-2">
          <Input
            id="name"
            name="name"
            autoComplete="off"
            required
            aria-invalid={error !== null}
            aria-describedby={error === null ? undefined : "create-key-error"}
          />
          <Button type="submit" disabled={isSubmitting}>
            {isSubmitting ? "Creating..." : "Create key"}
          </Button>
        </div>
        {error && (
          <p id="create-key-error" role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </form>

      {/* The React key resets the "Copied" label when another key is created. */}
      {newKey && <NewKeyCard key={newKey.id} name={newKey.name} apiKey={newKey.key} />}
    </section>
  );
}
