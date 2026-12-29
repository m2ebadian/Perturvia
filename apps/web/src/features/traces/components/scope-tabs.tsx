import Link from "next/link";
import { buttonVariants } from "@/components/ui/button";
import type { TraceScope } from "@/features/traces/types";

const TABS: { scope: TraceScope; label: string; href: string }[] = [
  { scope: "all", label: "All", href: "/runs" },
  { scope: "mine", label: "Mine", href: "/runs?scope=mine" },
  { scope: "public", label: "Public", href: "/runs?scope=public" },
];

interface ScopeTabsProps {
  current: TraceScope;
  isSignedIn: boolean;
}

/** Links that filter the runs list. "Mine" is only there for a signed-in user. */
export function ScopeTabs({ current, isSignedIn }: ScopeTabsProps) {
  const tabs = TABS.filter((tab) => tab.scope !== "mine" || isSignedIn);

  return (
    <nav aria-label="Filter runs" className="mb-4 flex gap-1">
      {tabs.map((tab) => {
        const isCurrent = tab.scope === current;
        return (
          <Link
            key={tab.scope}
            href={tab.href}
            aria-current={isCurrent ? "page" : undefined}
            className={buttonVariants({ variant: isCurrent ? "secondary" : "ghost", size: "sm" })}
          >
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
