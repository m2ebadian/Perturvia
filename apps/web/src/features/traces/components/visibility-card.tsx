"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { VisibilityLabel } from "@/features/traces/components/visibility-label";

const GENERIC_ERROR = "Could not change the visibility. Please try again.";

interface VisibilityCardProps {
  runId: string;
  isPublic: boolean;
}

/** Shows who can see a run, with a button to change it. */
export function VisibilityCard({ runId, isPublic }: VisibilityCardProps) {
  const router = useRouter();
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleChange() {
    setIsSubmitting(true);
    setError(null);
    try {
      const response = await fetch(`/api/runs/${runId}/visibility`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_public: !isPublic }),
      });
      if (response.ok) {
        // The server reads the run again, so the card shows what was really saved.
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
    <Card size="sm" className="mb-8">
      <CardHeader>
        <CardTitle>
          <VisibilityLabel isPublic={isPublic} />
        </CardTitle>
        <CardDescription>
          {isPublic ? "Anyone can see this run." : "Only you can see this run."}
        </CardDescription>
        <CardAction>
          <Button variant="outline" onClick={handleChange} disabled={isSubmitting}>
            {isPublic ? "Make private" : "Make public"}
          </Button>
        </CardAction>
      </CardHeader>
      {error && (
        <CardContent>
          <p role="alert" className="text-destructive">
            {error}
          </p>
        </CardContent>
      )}
    </Card>
  );
}
