import Link from "next/link";
import { AuthControl } from "@/features/auth/components/auth-control";
import { currentUser } from "@/features/auth/current-user";

export async function SiteHeader() {
  const user = await currentUser();

  return (
    <header className="border-b">
      <div className="mx-auto flex h-14 max-w-5xl items-center justify-between px-4">
        <Link href="/" className="font-semibold">
          Perturvia
        </Link>
        <AuthControl displayName={user?.displayName ?? null} />
      </div>
    </header>
  );
}
