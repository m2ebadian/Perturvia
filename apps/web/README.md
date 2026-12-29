# Perturvia Web

Next.js frontend for Perturvia.

The application currently provides an interface for registering and viewing agents. Additional monitoring and execution-inspection features are under development.

## Stack

Next.js, React, TypeScript, and Tailwind CSS.

## Running locally

From the repository root:

```bash
docker compose up -d --build
```

Open `http://localhost:3000`.

The frontend communicates with the FastAPI backend, which runs on port 8000.

## Sign-in

People sign in with GitHub. The site runs without this setup, but nobody can sign in. The decision is in [ADR 0002](../../docs/adr/0002-website-sign-in.md).

1. Create a GitHub OAuth app (GitHub Settings > Developer settings > OAuth Apps) with the homepage URL `http://localhost:3000` and this callback URL:

   ```
   http://localhost:3000/api/auth/callback/github
   ```

2. Copy `apps/web/.env.example` to `apps/web/.env` if you don't have one yet, and set:

   - `GITHUB_CLIENT_ID`: the OAuth app's client id
   - `GITHUB_CLIENT_SECRET`: the OAuth app's client secret
   - `BETTER_AUTH_SECRET`: encrypts the session cookie. At least 32 random characters, for example from `openssl rand -base64 32`
   - `BETTER_AUTH_URL`: the website's own URL, `http://localhost:3000`

   Sign-in also calls the API, so `PERTURVIA_WEB_KEY` must be set too. The command that creates it is in `.env.example`.

3. Add your GitHub username to `PERTURVIA_ALLOWED_USERS` in `apps/api/.env`, because sign-up is invite-only.
4. Run `docker compose up -d api web` to load the new settings.

Open the site at `http://localhost:3000`, not `http://127.0.0.1:3000`. To the browser these are two different sites, and sign-in only works on the one in `BETTER_AUTH_URL`.

## Development

The web container may not notice new files ([#80](https://github.com/m2ebadian/Perturvia/issues/80)). If a new page is missing or an import can't be resolved, run `docker compose restart web`.

To work on the frontend separately:

```bash
cd apps/web
npm ci
npm run dev
```

Run `npm run lint` to check for linting issues.
