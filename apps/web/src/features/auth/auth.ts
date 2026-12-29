import "server-only";

import { betterAuth } from "better-auth";
import { APIError, createAuthMiddleware } from "better-auth/api";
import { ApiUnavailableError, InviteOnlyError, registerUser } from "@/lib/api/user";

const SEVEN_DAYS_IN_SECONDS = 60 * 60 * 24 * 7;

// Every Better Auth 1.7.32 route except the three the website uses: /sign-in/social,
// /callback/:id and /sign-out. Check this list when upgrading Better Auth.
// currentUser() reads the session on the server, which this list does not affect.
const UNUSED_PATHS = [
  "/account-info",
  "/change-email",
  "/change-password",
  "/delete-user",
  "/delete-user/callback",
  "/error",
  "/get-access-token",
  "/get-session",
  "/link-social",
  "/list-accounts",
  "/list-sessions",
  "/ok",
  "/refresh-token",
  "/request-password-reset",
  "/reset-password",
  "/revoke-other-sessions",
  "/revoke-session",
  "/revoke-sessions",
  "/send-verification-email",
  "/sign-in/email",
  "/sign-up/email",
  "/unlink-account",
  "/update-session",
  "/update-user",
  "/verify-email",
  "/verify-password",
];

// The website never calls GitHub for a user, so it doesn't keep their tokens.
const NO_GITHUB_TOKENS = { accessToken: null, refreshToken: null, idToken: null };

// Better Auth reads BETTER_AUTH_SECRET and BETTER_AUTH_URL from the environment itself.
// There is no database: the session lives in an encrypted cookie.
export const auth = betterAuth({
  disabledPaths: UNUSED_PATHS,
  hooks: {
    // disabledPaths only matches exact paths, so it can't cover /reset-password/:token.
    before: createAuthMiddleware(async (context) => {
      if (context.path.startsWith("/reset-password/")) {
        throw new APIError("NOT_FOUND");
      }
    }),
  },
  onAPIError: {
    errorURL: "/sign-in",
  },
  socialProviders: {
    github: {
      // Empty when unset, so the site still builds and runs without sign-in.
      clientId: process.env.GITHUB_CLIENT_ID ?? "",
      clientSecret: process.env.GITHUB_CLIENT_SECRET ?? "",
      disableDefaultScope: true,
      // Picks up a renamed GitHub account at the next sign-in.
      overrideUserInfoOnSignIn: true,
      mapProfileToUser: (profile) => ({
        name: profile.login,
        // Better Auth needs an email. A placeholder keeps the real one out of the cookie.
        email: `${profile.id}@github.invalid`,
        // Keeps the avatar URL out of the cookie. The types don't allow null here.
        image: undefined,
      }),
    },
  },
  account: {
    // Keeps the GitHub token out of the browser's cookies.
    storeAccountCookie: false,
  },
  session: {
    expiresIn: SEVEN_DAYS_IN_SECONDS,
    disableSessionRefresh: true,
    additionalFields: {
      // input: false stops the browser from changing these through /update-session.
      perturviaUserId: { type: "string", input: false },
      displayName: { type: "string", input: false },
    },
  },
  advanced: {
    ipAddress: {
      disableIpTracking: true,
    },
  },
  databaseHooks: {
    account: {
      create: { before: async () => ({ data: NO_GITHUB_TOKENS }) },
      update: { before: async () => ({ data: NO_GITHUB_TOKENS }) },
    },
    session: {
      create: {
        before: async (session, context) => {
          if (!context) {
            throw new Error("A session can only be created by a sign-in request");
          }

          const { internalAdapter } = context.context;
          const user = await internalAdapter.findUserById(session.userId);
          const accounts = await internalAdapter.findAccounts(session.userId);
          const githubAccount = accounts.find((account) => account.providerId === "github");
          if (!user || !githubAccount) {
            throw new Error("The new session has no GitHub account");
          }

          try {
            const registeredUser = await registerUser({
              githubId: githubAccount.accountId,
              username: user.name,
            });
            return {
              data: {
                perturviaUserId: registeredUser.id,
                displayName: registeredUser.displayName,
              },
            };
          } catch (error) {
            // Better Auth redirects to /sign-in with ?error=<code> and sets no session.
            if (error instanceof InviteOnlyError) {
              throw new APIError("FORBIDDEN", { code: "invite_only", message: error.message });
            }
            if (error instanceof ApiUnavailableError) {
              console.error("Could not register the user:", error);
              throw new APIError("SERVICE_UNAVAILABLE", {
                code: "api_unavailable",
                message: "Perturvia isn't available right now",
              });
            }
            throw error;
          }
        },
      },
    },
  },
});
