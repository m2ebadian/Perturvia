import { Globe, Lock } from "lucide-react";

export function VisibilityLabel({ isPublic }: { isPublic: boolean }) {
  const Icon = isPublic ? Globe : Lock;
  return (
    <span className="inline-flex items-center gap-1.5">
      <Icon aria-hidden className="size-3.5 text-muted-foreground" />
      {isPublic ? "Public" : "Private"}
    </span>
  );
}
