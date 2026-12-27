# Perturvia Gateway

An MCP gateway that agents connect to over Streamable HTTP. It forwards their tool calls to the repository tools in `apps/mcp-server`, applies the run's faults, and records every call as a span. See [ADR 0001](../../docs/adr/0001-mcp-gateway.md).

It has no authentication yet, so it is only reachable from your own machine.

## Connecting

```
http://localhost:8100/mcp/<run-token>/<agent-name>
```

- Create a run with `POST /v1/runs` on the API. Its `gateway_url` contains the run token; add the agent name to the end.
- `<agent-name>`: 1–64 letters, numbers, `-` or `_`. Anything else gets a 404.
- An unknown or expired token gets a 404. If the API can't be reached, the agent gets a 503 and can try again.

## How it works

- The first connection for a run token asks the API for the run's id, seed, faults, expiry time and report schema. The answer is kept until the run ends or the gateway stops.
- That connection also starts one repo-tools process, sandboxed to the benchmark fixture. Every agent on that token shares it.
- Without a fault, tool results are passed on unchanged, including tool errors. Tool lists only gain `submit_report`.
- Each agent has its own random generator, seeded from the run's seed and the agent's name. Every tool call uses one draw; listing tools uses none. The fault logic is in `perturvia.faults`.
- If the process crashes, can't start or takes too long, the agent gets a tool error. Details go to the gateway log.
- A crashed process is not restarted, because that would hide a real failure during a run. Use another run token or restart the gateway.
- A run's process is stopped when the run ends. Every 60 seconds the gateway asks the API for the status of each run it holds, so this includes runs the API ended, such as inactive ones. If the API can't be reached, the run is kept and checked again next time.
- A call still in progress when its run ends gets a tool error.
- All processes are stopped when the gateway shuts down.
- Run tokens are cut to their first 4 characters in the logs.

## Spans

Every tool call becomes one span on the run. Spans are sent to the API in the background, so a tool call never waits for it. If the API is down or rejects a batch, those spans are dropped and the log says how many. On shutdown the gateway tries to send what is left for up to 3 seconds.

`error_type` says why a call failed:

| `error_type` | Meaning |
|---|---|
| `unavailable`, `timeout` | Injected fault |
| `tool_error` | The tool returned an error |
| `gateway_timeout` | The tool took longer than the call timeout |
| `upstream_unavailable` | The repo-tools process crashed or didn't start |
| `cancelled` | The agent disconnected or gave up during the call |

`fault` is only set if a fault was applied. If a malformed or injection fault was drawn but the real call failed, there was nothing to change, so `fault` is null and the drawn type is in `attributes["perturvia.fault_drawn"]`.

Restarting the gateway during a run restarts its fault schedules, so its results can't be compared with other runs. Span numbers continue from the last one the API stored. Create a new run instead.

## Submitting a report

The gateway adds one tool of its own, `submit_report`. Its input schema is the benchmark's report schema.

- It is never faulted, uses no random draw and records no span, so reporting doesn't change a seed's faults.
- The gateway first waits up to 5 seconds for the spans of earlier tool calls to be sent, then sends the report to the API.
- An accepted report ends the run. The agent is not told its score.
- An invalid report is a tool error that lists what is wrong and how many attempts are left. After the last one the run ends as failed.
- If the API can't be reached, the agent is asked to try again and the run goes on.
- After a run ends or its token expires, the gateway forgets it and stops its repo-tools process. A call that was already on its way gets "This run has ended."; later requests get a 404, except a DELETE that closes the MCP session, which gets a 204.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `PERTURVIA_GATEWAY_KEY` | none, required | Service key the gateway sends to the API. The gateway doesn't start if it is missing or doesn't look like a key |
| `PERTURVIA_API_URL` | `http://localhost:8000` | The Perturvia API. Compose sets it to `http://api:8000` |
| `PERTURVIA_GATEWAY_HOST` | `127.0.0.1` | Address to listen on. Compose sets it to `0.0.0.0` inside the container |
| `PERTURVIA_GATEWAY_CALL_TIMEOUT_S` | `30` | Seconds a tool call or tool listing may take, including waiting for the process to start |

### Getting the key

With the API running, create a service key from the repository root. It is printed once:

```bash
docker compose exec api uv run python -m app.keys create-service --name gateway
```

Copy `apps/gateway/.env.example` to `apps/gateway/.env` and put the key there. Git ignores that file.

## Running locally

```bash
uv sync
uv run --env-file .env main.py
```

The API must be running too. From another terminal, create a run with your personal key (see [Getting a personal key](../../docs/connecting-agents.md#getting-a-personal-key)) and connect Claude Code with the `gateway_url` from the answer:

```bash
curl -X POST http://localhost:8000/v1/runs -H "Content-Type: application/json" \
  -H "Authorization: Bearer <your-personal-key>" \
  -d '{"benchmark": "repo_analysis@2", "faults": {"error_rate": 0.2}}'
claude mcp add --transport http perturvia-test <gateway_url>claude
```

The `gateway_url` ends with a slash. The `claude` after it is the agent's name.

## Running in Docker

Compose reads the env file of every service, so create `apps/api/.env` from `apps/api/.env.example` first, even if you only run the gateway. This also starts the API and the database, and the database must be migrated (see the API's README). The gateway also needs [its key](#getting-the-key) in `apps/gateway/.env`. Then, from the repository root:

```bash
docker compose up -d --build gateway
```

The URL is the same as when running locally, so stop a local gateway first.

- The port is published on `127.0.0.1` only. Keep it that way until the gateway has authentication.
- The image contains the gateway, the `perturvia` package, the repo tools and the benchmark fixture, with all packages installed. The source is not mounted, so rebuild after changing any of them.
- See the log with `docker compose logs gateway`.

## Development

```bash
uv run pytest -v
uv run ruff check .
uv run ruff format --check .
```

The tests use a fake API but start the real repo-tools server, so `uv` must be on the `PATH`.
