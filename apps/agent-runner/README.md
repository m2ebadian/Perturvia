# Perturvia Agent Runner

The reference repo-analyst agent: a LangGraph loop around a local Qwen model in Ollama. It is a plain MCP client of the [gateway](../gateway/README.md) and contains no Perturvia code. The gateway and the API handle the faults, spans, report and scoring.

To test another agent the same way, see [docs/connecting-agents.md](../../docs/connecting-agents.md).

## Running it

You need [Ollama](https://ollama.com) with the model (`ollama pull qwen3.5:9b`), and the API, database and gateway running. See the [gateway's README](../gateway/README.md#running-in-docker) for starting them with Compose.

1. Create a run. The benchmark, seed and faults are set here, not in the agent:

   ```bash
   curl -X POST http://localhost:8000/v1/runs -H "Content-Type: application/json" \
     -d '{"benchmark": "repo_analysis@2", "seed": 7, "faults": {"error_rate": 0.2}}'
   ```

2. Start the agent with the `gateway_url` from the answer:

   ```bash
   cd apps/agent-runner
   uv sync
   uv run main.py --gateway-url <gateway_url>
   ```

The `gateway_url` contains the run token, so don't share or commit it.

The agent gets the task from `benchmarks/repo_analysis/benchmark.json`, followed by the instruction to submit its findings with `submit_report`. When it stops, its last message is printed. The score is not printed: it is stored with the run.

If it runs out of steps, or stops without submitting a report, the API ends the run as `no_report` after 10 minutes without activity.

## Flags

| Flag | Default | Purpose |
|---|---|---|
| `--gateway-url` | required | The `gateway_url` from `POST /v1/runs`, including its final slash |
| `--agent-name` | `agent` | The name the run records for this agent. It also decides which faults the agent gets |

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `PERTURVIA_MODEL` | `qwen3.5:9b` | The Ollama model. It must support tool calls |
| `PERTURVIA_MAX_STEPS` | `40` | Most graph steps before the agent is stopped. One model call is a step, and so is running the tools it asked for |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Where Ollama runs. Read by the Ollama client |

## Development

```bash
uv run ruff check .
uv run ruff format --check .
```
