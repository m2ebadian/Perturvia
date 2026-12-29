import "server-only";

/** A 403 response if the request didn't come from the website's own pages, otherwise null. */
export function refuseOtherOrigins(request: Request): Response | null {
  const websiteOrigin = getWebsiteOrigin();
  if (websiteOrigin !== null && request.headers.get("Origin") === websiteOrigin) {
    return null;
  }
  return Response.json({ error: "This request must come from the website" }, { status: 403 });
}

/** The origin of BETTER_AUTH_URL, or null if it isn't a web address. */
function getWebsiteOrigin(): string | null {
  const url = process.env.BETTER_AUTH_URL ?? "";
  // "localhost:3000" is a valid URL with the origin "null", which browsers also send for
  // sandboxed pages. So the scheme is required.
  if (!/^https?:\/\//.test(url) || !URL.canParse(url)) {
    console.error("BETTER_AUTH_URL must be set to the website's URL, starting with http(s)://");
    return null;
  }
  return new URL(url).origin;
}
