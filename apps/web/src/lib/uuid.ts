// Any 8-4-4-4-12 hex string. Deliberately not version-specific: the API accepts
// any UUID, and some trace IDs don't carry a standard version digit.
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuid(value: string): boolean {
  return UUID_PATTERN.test(value);
}
