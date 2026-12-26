# repo_analysis benchmark

Tests whether an agent can analyze a small codebase through read-only tools and report accurate, evidence-backed findings.

The agent analyzes `fixture/`, a small fictional FastAPI app ("Bookshelf"). The fixture is test data: it is never installed or run.

## What it checks

`benchmark.json` holds the `task` prompt and the `ground_truth` a correct answer must match:

- **endpoints**: every real route as `METHOD /full/path`. Two traps:
  - The books router declares `prefix="/books"` only in `app/routers/books.py`, so an agent must read that file to get the full paths.
  - `app/main.py` contains a commented-out `/search` route. It is not an endpoint.
- **dependencies**: the 4 runtime packages in `pyproject.toml`. Dev dependencies (`pytest`, `httpx`) do not count.
- **test_framework**: `pytest`.
- **key_files**: the files a correct analysis must read, relative to `fixture/`.

The API scores each run when its report is accepted, using `score_report` from the SDK (`perturvia.benchmarks.repo_analysis`).

## Running it with any agent

Agents connect through the gateway, which gives them read-only tools for the fixture. Create a run, point the agent at its gateway URL, and give it the `task` as its prompt. See [docs/connecting-agents.md](../../docs/connecting-agents.md) for the steps and working configs.

The benchmark depends on no agent's code. `benchmark.json` is plain JSON, so agents in any language can load it.

The reference agent in `apps/agent-runner` connects the same way.
