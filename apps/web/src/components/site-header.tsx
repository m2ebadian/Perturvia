import Link from "next/link";
import { AuthControl } from "@/features/auth/components/auth-control";

export function SiteHeader() {
  return (
    <header className="border-b">
      <div className="mx-auto flex h-14 max-w-5xl items-center justify-between px-4">
        <Link href="/" className="font-semibold">
          Perturvia
        </Link>
        <AuthControl />
      </div>
    </header>
  );
}
