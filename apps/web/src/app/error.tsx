"use client";

import { Button } from "@/components/ui/button";

// In production Next.js hides the error's message from the browser, so this page can't tell
// errors apart. The reason is in the server log.
export default function ErrorPage({ retry }: { retry: () => void }) {
  return (
    <main className="mx-auto max-w-5xl px-4 py-8">
      <h1 className="mb-4 text-2xl font-bold tracking-tight">
        Perturvia isn&apos;t available right now
      </h1>
      <Button variant="outline" onClick={() => retry()}>
        Try again
      </Button>
    </main>
  );
}
