# ADR 0002: Website sign-in with Better Auth

**Status:** Proposed · **Date:** 2026-12-27

## Context

- People need to sign in to the website to see their private runs and manage their API keys (#62).
- The API owns users (#35). The website calls it from its server with a service key and `X-Perturvia-User-Id`, so no key reaches the browser.
- The website has no database, and shouldn't get one just for sign-in.
- GitHub is the only sign-in provider for now. Sign-up is invite-only.

## Options

- **Better Auth, stateless.** Maintained, works without a database since 1.4, and the Auth.js team has joined it.
- **Auth.js v5.** Works without a database, but still in beta, and its project is now part of Better Auth.
- **A hosted service (Clerk, Auth0).** Keeps users in a third-party service, which conflicts with the API owning them.
- **Our own OAuth code.** Small, but easy to get subtly wrong (`state`, cookie signing and flags).

## Decision

- Better Auth with no database, GitHub provider only.
- After GitHub sign-in, the website's server calls `POST /v1/users` with its service key. On 403 it shows "Perturvia is invite-only for now" and creates no session.
- The website calls `POST /v1/users` once per sign-in, from Better Auth's session-create hook, and stores the returned Perturvia user id and display name in the encrypted session cookie, marked `input: false` so the browser can't change them.
- Besides what Better Auth needs itself (its own ids, a session token, timestamps and a placeholder email), the cookie holds no GitHub token, real email or IP address.
- Every API call for a user goes from the website's server, with the service key and that user id.

## Consequences

- A session can't be ended on the server before its cookie expires. The API still checks `disabled_at` on every request, so a disabled user is locked out anyway.
- New secrets for the website: `BETTER_AUTH_SECRET`, and a GitHub OAuth app's client id and secret.
- A new dependency: `better-auth`.
- A session lasts a fixed 7 days from sign-in. Activity doesn't extend it, so people sign in again weekly.
