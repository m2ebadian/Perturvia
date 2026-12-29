# Perturvia API

FastAPI backend for Perturvia. Handles agent registration, MCP execution traces, and PostgreSQL persistence.

## Stack

Python 3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL, and pytest.

## Running locally

From the repository root:

```bash
docker compose up -d --build
docker compose exec api uv run alembic upgrade head
```

The API runs at `http://localhost:8000`. Interactive API documentation is available at `/docs`.

## Endpoints

Every write needs an API key in the header `Authorization: Bearer <key>`. Reads don't, but `GET /v1/traces` only returns public runs without one. There are two kinds of keys:

- A personal key acts for the user who owns it
- A service key is for the website and the gateway. It can act for a user by sending their id in `X-Perturvia-User-Id`

A missing or invalid key gets a 401. "Needs a user" below means a personal key, or a service key acting for a user.

- `GET /health` and `GET /health/db` — Health checks
- `POST /agents` — Register an agent. Needs any key
- `GET /agents` — List agents
- `GET /agents/{agent_id}` — Get an agent
- `POST /v1/runs` — Create a run for a benchmark and get its gateway URL. The URL contains the run token and is only returned once. Needs a user. The run belongs to them and is private
- `POST /v1/runs/connect` — Called by the gateway when an agent connects. Exchanges the run token for the run's settings
- `POST /v1/runs/status` — Called by the gateway to check whether a run has ended. Returns the run's status and changes nothing
- `POST /v1/runs/report` — Called by the gateway when an agent submits its report. A valid report completes the run and is scored; an invalid one returns the errors to fix
- `GET /v1/traces` and `GET /v1/traces/{trace_id}` — Read runs and SDK traces: the public ones, plus the user's own. A hidden one returns 404. `GET /v1/traces` takes a `scope`:
  - `all` (the default) — The public runs, plus the user's own
  - `mine` — Only the user's runs, public and private. Returns 401 without a user
  - `public` — Only public runs, including the user's own public ones
- `POST /v1/traces` — Start an SDK trace. Needs a user, who becomes its owner
- `PATCH /v1/traces/{trace_id}` and `PUT /v1/traces/{trace_id}/outcome` — Finish or score an SDK trace. Needs its owner. Gateway runs return 409
- `POST /v1/traces/{trace_id}/spans` — Add spans. SDK traces need their owner. Gateway runs need a service key that acts for nobody

Every run and trace is returned with `is_owner`, which is `true` if it belongs to the user the request is for, and `false` without a user. The owner's id is never returned.

It also has `can_publish`, which is `true` only if the run belongs to that user and they are an admin (see `PERTURVIA_ADMIN_GITHUB_IDS`). The website uses it to decide whether to offer making the run public.

`connect`, `status` and `report` need a service key as well as the run token.

These endpoints are for the website and need a service key. All except `POST /v1/users` need it to act for a user:

- `POST /v1/users` — Called when someone signs in. Creates the user (201) or updates their name (200). Returns 403 if a new user isn't invited or the account is disabled
- `POST /v1/keys` — Create a personal API key. The key is only returned once. A user can have at most 10 active keys
- `GET /v1/keys` — List the user's keys, newest first
- `DELETE /v1/keys/{key_id}` — Revoke one of the user's keys
- `PATCH /v1/runs/{run_id}` — Make one of the user's runs public or private, with `{"is_public": true}` or `false`. Only for admins: other owners get a 403. Returns 404 for anyone else's run

## Commands

Run these in `apps/api` with `DATABASE_URL` set, or in the container with `docker compose exec api` in front:

- `uv run python -m app.keys create-service --name web` — Create a service key and print it once
- `uv run python -m app.keys revoke --prefix pvk_ab12` — Revoke the service key that starts with these 8 characters
- `uv run python -m app.keys disable-user --name <username>` — Disable a user, so their keys stop working and the website can't act for them. If several users have the same name, use `--github-id <id>` instead

## Configuration

- `PERTURVIA_SIGNUP` — Who can create an account: `invite` (the default) or `open`. Any other value means `invite`
- `PERTURVIA_ALLOWED_USERS` — GitHub usernames that may create an account in invite mode, separated by commas. Upper and lower case are the same. Empty by default, so nobody new can sign up. Existing users aren't affected
- `PERTURVIA_ADMIN_GITHUB_IDS` — GitHub numeric ids of the admins, separated by commas. Only admins can make their runs public or private. Use ids, not usernames, because a username can be renamed and taken by someone else. `https://api.github.com/users/<username>` shows a user's `id`. Empty by default, so nobody is an admin
- `PERTURVIA_GATEWAY_PUBLIC_URL` — Base URL used in the gateway URLs of new runs. Defaults to `http://localhost:8100`
- `PERTURVIA_INACTIVE_AFTER_S` — Seconds a running gateway run may go without a connect or a span batch before it is ended as `no_report`. Must be positive. Defaults to `600`
- `PERTURVIA_SWEEPER_ENABLED` — Set to `false` to turn off the background loop that ends inactive and expired runs every 60 seconds. On by default

## Testing

Tests use pytest. Database-backed tests require a separate PostgreSQL database and the `TEST_DATABASE_URL` environment variable. The test database name must end in `_test`.

Ruff is used for linting and formatting.
