# ADR 0001: Test any agent through an MCP gateway

**Status:** Accepted · **Date:** 2026-12-22

## Context

**Today**
- To be tested, an agent has to import the Perturvia SDK and wrap its MCP tools with `traced_tools()`. Fault injection and tracing happen inside the agent's own process.
- The agent runner also decides which benchmark to score against (see issue #27), so scoring knowledge lives in the agent's code instead of in Perturvia.

**Problem**
- Anyone using a different agent, such as Claude Code, OpenCode or a CrewAI team, would have to rewrite their code to fit Perturvia. That breaks the goal of being agent- and model-agnostic.
- Because benchmark logic sits inside one agent, every new agent would need to repeat it, and getting it wrong produces fake results.

**Goal**
- An agent can be tested without changing its code, only its configuration.
- This works the same for single agents and multi-agent systems, and every tool call is recorded with which agent made it.
- Scoring happens in Perturvia, not in the agent.

**Constraints**
- One developer.
- Deadline: deployed and usable by about Jan 22, 2027.
- Running other people's agents on our server is expensive and a security risk, so their agents run on their own machines.
- Most agents already get their tools through MCP.

## Decision

**Interception point: an MCP gateway between agents and their tools.**
- Agents connect to the gateway as if it were the tool server. The gateway records each tool call, can inject a fault, and forwards the call to the real tools.
- This is the only option that both works without changing the agent's code and can change calls, not just watch them.

**Transport: Streamable HTTP first.**
- A hosted, usable deployment needs agents to connect over the network, which stdio can't do. Because the gateway is on the internet, requests need authentication.
- A local stdio mode may come later as an option.

**Fault logic: one shared implementation.**
- The gateway imports the existing fault code (`FaultPolicy` and the fault behaviors) from the `perturvia` package instead of copying it.
- The SDK stays as an optional integration but is no longer required to use Perturvia.

**Where it runs: a separate service, `apps/gateway`, in the same repo and Compose file.**
- Failure isolation: the gateway injects faults on purpose and holds connections open for the length of each agent's run. A bug, overload or blocking call there must not take down the API or dashboard.
- Different workload and security boundary: long-lived agent sessions exposed to the internet, compared with short request-response calls for the dashboard.
- Cost: one more service to build, configure and deploy, and one more network hop. Worth it for the isolation. This is still a modular monolith, not microservices: one repo, and one database owned by the API.

**Saving spans: through the existing `/v1` ingestion API, not straight to Postgres.**
- The API stays the only service that writes to the database. Validation, constraints and idempotent inserts stay in one place, and schema changes only touch one service.
- The gateway batches spans and sends them in the background, like the SDK's exporter, so a slow API never delays the agent's tool calls.
- If the API is down, the gateway still forwards every tool call and logs that the spans were dropped. Telemetry never breaks the agent being tested.

**Runs and identity**
- A run is created before any agent connects, from the dashboard or with `POST /v1/runs` using an API key. It records the benchmark, fault policy and seed, and is stored as a trace.
- The response includes a gateway URL for that run: `https://<gateway>/mcp/<run-token>/<agent-name>`. The developer puts this URL in the agent's MCP config. That is the only change to the agent.
- The run token is random (256 bits) and separate from the run ID, because our UUIDv7 IDs encode their creation time and are partly guessable. The token only works for that run, and expires when the run ends or after 24 hours. Only a hash of it is stored, like a password.
- The URL is used instead of headers because every MCP client supports a server URL, but not every client supports custom headers. The long-lived API key is never put in a URL.
- Each agent in a multi-agent system uses its own `<agent-name>` (letters, numbers, `-` and `_`, max 64 characters). Every span records the agent that made the call.

**Final answer**
- The gateway adds a `submit_report(report)` tool to the benchmark's tools. The first call ends the run and the report is scored on the server. Later calls get an error saying a report was already submitted.
- `submit_report` is never faulted and does not use a random draw. Faults apply only to the benchmark's tools, so scoring is never affected by injection.
- If no agent submits a report, the run ends after 10 minutes without activity, with outcome "no report". This is recorded as a failure with its own reason, separate from a wrong report.

**Reproducibility with several agents**
- Each agent gets its own random generator, seeded from the run seed and the agent's name with SHA-256. Each agent's fault schedule then stays the same however the agents' calls interleave.
- Python's built-in `hash()` is not used, because it changes every time the process starts.
- Limit: a seed fixes which of an agent's calls get faults, by call order. It does not make the LLM repeat itself. If one agent sends several tool calls in parallel, their order can still vary. Experiments use repeated trials for this reason.

**Tools in v1**
- The gateway only proxies Perturvia's own benchmark tools: the read-only, sandboxed repository tools on the benchmark fixture.
- Proxying users' own MCP servers is out of scope for v1. It raises questions about their credentials and network access.

**Connecting to the real tools**
- For each run, the gateway starts the existing repo-tools MCP server (`apps/mcp-server`) as a child process over stdio, sandboxed to the benchmark fixture, and talks to it as an MCP client.
- Agents never reach the tools directly. Every call passes through the gateway.
- One tools process per run is simple and keeps runs isolated from each other. The cost is memory per active run, which is fine at our scale.

**Security minimum for a public deployment**
- An API key is required to create runs. Run tokens only reach their own run, and expire.
- Rate limits per API key and per run token.
- Tools stay read-only and sandboxed. HTTPS through Caddy.

## Alternatives considered

- **Keep the SDK as the only integration.** Rejected: every agent would need code changes, which is the problem this ADR solves.
- **Receive OpenTelemetry traces from agents.** Rejected as the main integration: it can observe agents but cannot inject faults. It could later be added for recording LLM calls.
- **Run the gateway inside the FastAPI app.** Rejected: a bug, overload or blocking call in the gateway would take the API and dashboard down with it, and the two have different workloads and security boundaries.
- **Write spans straight to Postgres.** Rejected: two services writing the same tables means duplicated validation and schema changes in two places, for a speed gain telemetry doesn't need.
- **Put the run and agent in request headers.** Rejected: not every MCP client supports custom headers, and every client supports a URL.
- **One random generator per run.** Rejected: with several agents calling tools at the same time, the order of draws depends on timing, so a seed would no longer reproduce the faults.
- **Run users' agents on our servers.** Rejected: expensive, and a security risk with code we don't control.
- **Microservices.** Rejected: separate deployments and databases add operational work a one-person project can't justify. One service is split out for a specific reason.

## Consequences

**What we gain**
- Any agent that speaks MCP can be tested by changing one URL in its config, whatever its model or framework, including multi-agent systems.
- Scoring moves to the server, so every agent is scored the same way and agents can no longer produce wrong scores themselves.
- Per-agent fault schedules make multi-agent runs as reproducible as single-agent runs.

**What we give up**
- The gateway sees tool calls, not the LLM's reasoning or token usage. Our metrics are about tool behavior, so this is acceptable for v1.
- One more service to run and deploy, and a small network delay on every tool call.
- Only Perturvia's own benchmark tools can be tested in v1.

**Work this creates**
- A new service `apps/gateway`: Streamable HTTP MCP server, fault injection, span batching, and a stdio client for the repo tools.
- API: `POST /v1/runs`, API keys, hashed run tokens, new run statuses such as "no report", and server-side evaluation.
- A `submit_report` tool and an inactivity timeout.
- Per-agent random generators derived with SHA-256.
- Compose, CI and deployment config for the new service.
- The agent runner becomes an example agent that connects through the gateway like any other agent.



## Updates

- **2026-12-25 (#34):** The first valid report ends the run, not the first call. An invalid report is returned to the agent with its errors so it can fix it, and the fifth invalid report ends the run as failed. The API accepts the same report twice, so the gateway can retry if the API's answer is lost.
