# Perturvia Gateway

An MCP gateway that agents connect to over Streamable HTTP. It forwards their tool calls to the repository tools in `apps/mcp-server`. See [ADR 0001](../../docs/adr/0001-mcp-gateway.md).

This first version only proxies. It has no faults, spans or authentication yet, so it is only reachable from your own machine.

## Connecting

```
http://localhost:8100/mcp/<run-token>/<agent-name>
```

- `<run-token>`: any non-empty string for now.
- `<agent-name>`: 1–64 letters, numbers, `-` or `_`. Anything else gets a 404.

## How it works

- The first connection for a run token starts one repo-tools process, sandboxed to the benchmark fixture. Every agent on that token shares it.
- Tool lists and results are passed on unchanged, including tool errors.
- If the process crashes, can't start or takes too long, the agent gets a tool error. Details go to the gateway log.
- A crashed process is not restarted, because that would hide a real failure during a run. Use another run token or restart the gateway.
- All processes are stopped when the gateway shuts down.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `PERTURVIA_GATEWAY_HOST` | `127.0.0.1` | Address to listen on. Compose sets it to `0.0.0.0` inside the container |
| `PERTURVIA_GATEWAY_CALL_TIMEOUT_S` | `30` | Seconds a tool call or tool listing may take, including waiting for the process to start |

## Running locally

```bash
uv sync
uv run main.py
```

Then connect Claude Code from another terminal:

```bash
claude mcp add --transport http perturvia-test http://localhost:8100/mcp/dev/claude
```

## Running in Docker

Compose reads the env file of every service, so create `apps/api/.env` from `apps/api/.env.example` first, even if you only run the gateway. Then, from the repository root:

```bash
docker compose up -d --build gateway
```

The URL is the same as when running locally, so stop a local gateway first.

- The port is published on `127.0.0.1` only. Keep it that way until the gateway has authentication.
- The image contains the gateway, the repo tools and the benchmark fixture, with all packages installed. The source is not mounted, so rebuild after changing any of them.
- See the log with `docker compose logs gateway`.

## Development

```bash
uv run pytest -v
uv run ruff check .
uv run ruff format --check .
```

The tests start the real repo-tools server, so `uv` must be on the `PATH`.
