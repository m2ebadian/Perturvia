"use client";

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

type CopyStatus = "not copied" | "copied" | "failed";

interface NewKeyCardProps {
  name: string;
  apiKey: string;
}

/** Shows a key that was just created, with a button to copy it. */
export function NewKeyCard({ name, apiKey }: NewKeyCardProps) {
  const [copyStatus, setCopyStatus] = useState<CopyStatus>("not copied");

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(apiKey);
      setCopyStatus("copied");
    } catch {
      // Browsers only allow copying on HTTPS or localhost, and the user can refuse it.
      setCopyStatus("failed");
    }
  }

  return (
    <Card role="status">
      <CardHeader>
        <CardTitle className="break-words">Your new key: {name}</CardTitle>
        <CardDescription>Copy it now. It won&apos;t be shown again.</CardDescription>
        <CardAction>
          <Button variant="outline" onClick={handleCopy}>
            {copyStatus === "copied" ? "Copied" : "Copy"}
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-2">
        <code className="block rounded-md bg-muted p-3 font-mono break-all select-all">
          {apiKey}
        </code>
        {copyStatus === "failed" && (
          <p role="alert" className="text-destructive">
            Could not copy the key. Select it and copy it yourself.
          </p>
        )}
      </CardContent>
    </Card>
  );
}
