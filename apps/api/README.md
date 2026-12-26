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

- `GET /health` and `GET /health/db` — Health checks
- `POST /agents` — Register an agent
- `GET /agents` — List agents
- `GET /agents/{agent_id}` — Get an agent
- `POST /traces` — Store an MCP tool execution trace
- `GET /traces?run_id=<uuid>` — Retrieve traces for a run
- `GET /runs/{run_id}/metrics` — Reliability metrics for a run
- `POST /v1/runs` — Create a run for a benchmark and get its gateway URL. The URL contains the run token and is only returned once
- `POST /v1/runs/connect` — Called by the gateway when an agent connects. Exchanges the run token for the run's settings
- `POST /v1/runs/status` — Called by the gateway to check whether a run has ended. Returns the run's status and changes nothing
- `POST /v1/runs/report` — Called by the gateway when an agent submits its report. A valid report completes the run and is scored; an invalid one returns the errors to fix

## Configuration

- `PERTURVIA_GATEWAY_PUBLIC_URL` — Base URL used in the gateway URLs of new runs. Defaults to `http://localhost:8100`
- `PERTURVIA_INACTIVE_AFTER_S` — Seconds a running gateway run may go without a connect or a span batch before it is ended as `no_report`. Must be positive. Defaults to `600`
- `PERTURVIA_SWEEPER_ENABLED` — Set to `false` to turn off the background loop that ends inactive and expired runs every 60 seconds. On by default

## Testing

Tests use pytest. Database-backed tests require a separate PostgreSQL database and the `TEST_DATABASE_URL` environment variable. The test database name must end in `_test`.

Ruff is used for linting and formatting.
