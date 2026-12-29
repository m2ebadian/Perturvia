import { SignInButton } from "@/features/auth/components/sign-in-button";
import { currentUser } from "@/features/auth/current-user";
import { CreateKeyForm } from "@/features/keys/components/create-key-form";
import { KeyTable } from "@/features/keys/components/key-table";
import { listKeys } from "@/lib/api/key";

export default async function KeysPage() {
  const user = await currentUser();
  if (user === null) {
    return (
      <main className="mx-auto w-full max-w-5xl px-4 py-8">
        <h1 className="text-3xl font-bold tracking-tight">API keys</h1>
        <p className="mb-4 text-muted-foreground">Sign in to manage your API keys.</p>

        <SignInButton />
      </main>
    );
  }

  const keys = await listKeys();

  return (
    <main className="mx-auto w-full max-w-5xl px-4 py-8">
      <header className="mb-8">
        <h1 className="text-3xl font-bold tracking-tight">API keys</h1>
        <p className="text-muted-foreground">Your agents use a key to send runs to Perturvia.</p>
      </header>

      <CreateKeyForm />
      <KeyTable keys={keys} />
    </main>
  );
}
