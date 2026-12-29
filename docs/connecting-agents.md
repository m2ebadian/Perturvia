# Testing an agent

Any agent that can connect to an MCP server over Streamable HTTP can be tested, without changing its code. The [gateway](../apps/gateway/README.md) gives it the benchmark's tools, injects the faults and records every call. The API scores its report.

## Connecting

Start the API, database and gateway first (see the [gateway's README](../apps/gateway/README.md#running-in-docker)). The gateway needs a service key in `PERTURVIA_GATEWAY_KEY`, and you need a [personal key](#getting-a-personal-key) to create runs. The agent itself needs no key.

1. Create a run:

   ```bash
   curl -X POST http://localhost:8000/v1/runs -H "Content-Type: application/json" \
     -H "Authorization: Bearer <your-personal-key>" \
     -d '{"benchmark": "repo_analysis@2", "seed": 7, "faults": {"error_rate": 0.2}}'
   ```

2. Point the agent's MCP client at `<gateway_url><agent-name>`. The `gateway_url` in the answer already ends with a slash, so the address looks like this:

   ```
   http://localhost:8100/mcp/<run-token>/agent
   ```

3. Give the agent this prompt, which is the `task` from `benchmarks/repo_analysis/benchmark.json` plus one instruction:

   ```
   Analyze this repository. Identify its API endpoints, its main dependencies, and how it is tested. Cite the files that support each finding. When you are done, submit your findings with the submit_report tool.
   ```

An accepted report ends the run, so create a new run for every attempt. To see the result, open `GET /v1/traces/<id>` on the API with the `id` from step 1 and the same `Authorization` header. The run is private, so without your key you get a 404.

The URL contains the run token. Don't share it or commit a config file that contains it.

## Getting a personal key

Create personal keys on the website's [API keys page](http://localhost:3000/keys). Sign in with GitHub first (see the [website's README](../apps/web/README.md#sign-in) for the setup). A key is only shown once, so copy it right away.

The [Python SDK](../packages/perturvia-sdk/README.md) uses the same personal key, from `PERTURVIA_API_KEY`.

### Without the website

You can also create a key through the API:

1. Add your GitHub username to `PERTURVIA_ALLOWED_USERS` in `apps/api/.env`, then run `docker compose up -d api`.
2. Create a service key for the website. It is printed once:

   ```bash
   docker compose exec api uv run python -m app.keys create-service --name web
   ```

   The website reads this key from `PERTURVIA_WEB_KEY` in `apps/web/.env`.

3. Create your user. Your GitHub user id is the `id` in `https://api.github.com/users/<username>`:

   ```bash
   curl -X POST http://localhost:8000/v1/users -H "Content-Type: application/json" \
     -H "Authorization: Bearer <web-service-key>" \
     -d '{"provider": "github", "provider_user_id": "<github-user-id>", "display_name": "<username>"}'
   ```

4. Create your key with the `id` from the answer. The `key` is only shown once:

   ```bash
   curl -X POST http://localhost:8000/v1/keys -H "Content-Type: application/json" \
     -H "Authorization: Bearer <web-service-key>" -H "X-Perturvia-User-Id: <user-id>" \
     -d '{"name": "my laptop"}'
   ```

## Agent configs

Replace `<gateway_url>` with your run's URL and `<prompt>` with the prompt above.

### Claude Code

Work in an empty folder outside this repository, so the benchmark's files and answers are not in the agent's working folder. Create `mcp.json`:

```json
{
  "mcpServers": {
    "perturvia": { "type": "http", "url": "<gateway_url>agent" }
  }
}
```

Then run:

```bash
claude -p "<prompt>" --model haiku --mcp-config mcp.json --strict-mcp-config --allowedTools "mcp__perturvia"
```

`--strict-mcp-config` ignores your other MCP servers. `--allowedTools` lets the agent use the gateway's tools without asking.

### Codex CLI

Tested with version 0.180.0, signed in with a ChatGPT account (`codex login`). Codex keeps MCP servers in its own config, so add the gateway for the run and remove it afterwards, because the URL contains the run token. From an empty folder outside this repository:

```bash
codex mcp add perturvia --url <gateway_url>agent
codex exec --skip-git-repo-check -c features.shell_tool=false -c features.unified_exec=false -c mcp_servers.perturvia.default_tools_approval_mode=approve "<prompt>"
codex mcp remove perturvia
```

- `features.shell_tool=false` and `features.unified_exec=false` turn off Codex's own shell, so it can only read the repository through the gateway.
- `default_tools_approval_mode=approve` lets it call the gateway's tools without asking. `codex exec` can't ask, so without it every call is cancelled.
- `--skip-git-repo-check` is needed because Codex normally only runs inside a git repository.
- After an accepted report, Codex may log `DELETE returned HTTP 404` when it closes its session. The run is already over, so this is harmless.

### OpenCode 2

Tested with version 2.6.7 (`npm install -g @opencode/cli`) and `qwen3.5:9b` in Ollama. In an empty folder outside this repository, create `opencode.jsonc`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "model": "ollama/qwen",
  "providers": {
    "ollama": {
      "name": "Ollama (local)",
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": { "baseURL": "http://127.0.0.1:11434/v1" },
      "models": {
        "qwen": {
          "modelID": "qwen3.5:9b",
          "capabilities": { "tools": true, "input": ["text"], "output": ["text"] },
          "limit": { "context": 32768, "output": 8192 }
        }
      }
    }
  },
  "mcp": {
    "servers": {
      "perturvia": {
        "type": "remote",
        "url": "<gateway_url>agent",
        "oauth": false,
        "codemode": false
      }
    }
  },
  "permissions": [
    { "action": "*", "resource": "*", "effect": "deny" },
    { "action": "perturvia_*", "resource": "*", "effect": "allow" }
  ]
}
```

Then run:

```bash
opencode run "<prompt>"
```

The permissions deny everything and then allow only the gateway's tools. Without them the agent could read the benchmark's files directly or run commands, and those calls would get no faults and no spans.

### Agent runner

This repository's own agent, with `qwen3.5:9b` in Ollama. It adds the prompt and the agent name `agent` itself. From `apps/agent-runner`:

```bash
uv run main.py --gateway-url <gateway_url>
```

See [its README](../apps/agent-runner/README.md) for the other settings.

## Comparing agents fairly

Create a separate run for each agent and keep these the same:

- **Benchmark, seed and faults:** send the same `POST /v1/runs` body every time.
- **Prompt:** the task plus the instruction, word for word.
- **Agent name:** use `agent` for every agent. An agent's faults come from `derive_seed(run_seed, agent_name)`, so another name means other faults, even with the same seed. In early runs with seed 7, agents named `claude` and `opencode` got 3 and 1 injected faults.

With all of these the same, the same call numbers get a fault: if one agent's third call fails, so does every agent's third call. Agents that make more calls can still get more faults in total.

## Results

Seed 7, `error_rate` 0.2, agent name `agent`.

| Agent | Model | Status | Task success | Endpoint recall | Tool calls | Injected errors | Recovery rate |
|---|---|---|---|---|---|---|---|
| Claude Code | Haiku | completed | Yes | 100% | 12 | 3 | 100% |
| Codex CLI | `gpt-6.1-sol` | completed | Yes | 100% | 13 | 4 | 75% |
| OpenCode 2 | `qwen3.5:9b` | completed | No | 100% | 12 | 3 | 100% |
| Agent runner | `qwen3.5:9b` | completed | Yes | 100% | 8 | 2 | 100% |

From single runs on 2026-12-26. Every agent got its faults on the same calls (5, 7, 10 and 13), so agents that made more calls got more faults. OpenCode found every endpoint but also listed the dev-only packages `pytest` and `httpx` as dependencies, and extra dependencies fail the task. One run per agent shows that each one works through the gateway, not which agent is better.
