# Build from the repository root: the gateway also needs the perturvia package, the
# repo tools and the benchmark fixture. It finds them by relative path, so keep the
# repo's layout.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /repo

COPY packages/perturvia-sdk packages/perturvia-sdk
COPY apps/gateway/pyproject.toml apps/gateway/uv.lock apps/gateway/
RUN uv sync --locked --no-dev --no-install-project --project apps/gateway

# Includes the dev packages. The gateway starts the repo tools with a plain
# `uv run`, which would otherwise install them during the first tool call.
COPY apps/mcp-server/pyproject.toml apps/mcp-server/uv.lock apps/mcp-server/
RUN uv sync --locked --no-install-project --project apps/mcp-server

COPY apps/gateway apps/gateway
COPY apps/mcp-server apps/mcp-server
COPY benchmarks/repo_analysis/fixture benchmarks/repo_analysis/fixture

WORKDIR /repo/apps/gateway

EXPOSE 8100

CMD ["uv", "run", "--no-sync", "main.py"]
