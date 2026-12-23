# Build from the repository root: the API also needs the perturvia package and the
# benchmarks. It finds them by relative path, so keep the repo's layout.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /repo/apps/api

COPY packages/perturvia-sdk /repo/packages/perturvia-sdk
COPY apps/api/pyproject.toml apps/api/uv.lock ./

RUN uv sync --locked --no-dev --no-install-project

COPY apps/api ./
COPY benchmarks/repo_analysis/benchmark.json /repo/benchmarks/repo_analysis/benchmark.json

EXPOSE 8000

CMD ["uv", "run", "--locked", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
