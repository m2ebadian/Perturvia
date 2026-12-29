export const API_URL = process.env.API_URL ?? "http://api:8000";

// Server only: without a NEXT_PUBLIC_ prefix, Next.js keeps this variable out of the
// browser. Read on each call, so a missing key only breaks writes, not the whole site.
export function getWebKey(): string {
  const key = process.env.PERTURVIA_WEB_KEY?.trim() ?? "";
  // The whole key is checked, because fetch can repeat a header it rejects in its
  // error message, which would put the key in the logs.
  if (!/^pvk_[A-Za-z0-9_-]+$/.test(key)) {
    throw new Error("PERTURVIA_WEB_KEY must be set to a service key that starts with pvk_");
  }
  return key;
}
