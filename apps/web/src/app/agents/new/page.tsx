import { AgentRegistrationForm } from "@/features/agents/components/agent-registration-form";
import { SignInButton } from "@/features/auth/components/sign-in-button";
import { currentUser } from "@/features/auth/current-user";

export default async function NewAgentPage() {
  const user = await currentUser();
  if (user === null) {
    return (
      <main>
        <h1>Register Agent</h1>
        <p>Sign in to register a new agent.</p>

        <SignInButton />
      </main>
    );
  }

  return (
    <main>
      <h1>Register Agent</h1>
      <p>Fill in the details below to register a new agent.</p>

      <AgentRegistrationForm />
    </main>
  );
}
