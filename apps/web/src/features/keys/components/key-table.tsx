import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { RevokeKeyButton } from "@/features/keys/components/revoke-key-button";
import type { ApiKey } from "@/features/keys/types";
import { formatUtc } from "@/features/traces/format";

export function KeyTable({ keys }: { keys: ApiKey[] }) {
  if (keys.length === 0) {
    return <p className="text-muted-foreground">You have no API keys yet.</p>;
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Name</TableHead>
          <TableHead>Key</TableHead>
          <TableHead>Created</TableHead>
          <TableHead>Last used</TableHead>
          <TableHead>
            <span className="sr-only">Revoke</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {keys.map((key) => (
          <TableRow
            key={key.id}
            className={key.revoked_at === null ? undefined : "text-muted-foreground"}
          >
            <TableCell className="max-w-xs truncate" title={key.name}>
              {key.name}
            </TableCell>
            <TableCell className="font-mono">{key.prefix}…</TableCell>
            <TableCell className="tabular-nums">{formatUtc(key.created_at)}</TableCell>
            <TableCell className="tabular-nums">
              {key.last_used_at === null ? "Never" : formatUtc(key.last_used_at)}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {key.revoked_at === null ? (
                <RevokeKeyButton keyId={key.id} keyName={key.name} />
              ) : (
                `Revoked ${formatUtc(key.revoked_at)}`
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
