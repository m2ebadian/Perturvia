import Link from "next/link";
import { redirect } from "next/navigation";
import { buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { SignInButton } from "@/features/auth/components/sign-in-button";
import { currentUser } from "@/features/auth/current-user";

/** Better Auth sends failed sign-ins here with ?error=<code>. */
export default async function SignInPage({ searchParams }: PageProps<"/sign-in">) {
  // Signing in from this page also returns to it, so this is the way on to the runs.
  if ((await currentUser()) !== null) {
    redirect("/runs");
  }

  const { error } = await searchParams;

  return (
    <main className="mx-auto w-full max-w-md space-y-4 px-4 py-12">
      {error !== undefined && <SignInError code={error} />}

      <Card>
        <CardHeader>
          <CardTitle>
            <h1 className="text-xl font-bold tracking-tight">Sign in to see your runs</h1>
          </CardTitle>
          <CardDescription>
            Public runs are open to everyone. Sign in to see your private runs and create API keys
            for your agents.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <SignInButton />
        </CardContent>
        <CardFooter className="text-xs text-muted-foreground">
          From GitHub, Perturvia only keeps your username and id.
        </CardFooter>
      </Card>
    </main>
  );
}

interface SignInErrorProps {
  /** From the URL, so anyone can set it. It only picks a message and is never shown. */
  code: string | string[];
}

function SignInError({ code }: SignInErrorProps) {
  return (
    <div role="alert" className="space-y-3 rounded-xl border p-4">
      <p className="font-medium">{errorMessage(code)}</p>
      {code === "invite_only" && (
        <Link href="/runs?scope=public" className={buttonVariants({ variant: "outline" })}>
          Browse public runs
        </Link>
      )}
    </div>
  );
}

function errorMessage(code: string | string[]): string {
  if (code === "invite_only") {
    return "Perturvia is invite-only for now";
  }
  if (code === "api_unavailable") {
    return "Perturvia isn't available right now";
  }
  return "Sign-in didn't work. Try again.";
}
