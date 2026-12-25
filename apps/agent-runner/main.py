"""Run the repo-analyst agent once against the repo-tools MCP server, traced by Perturvia."""

import argparse
import asyncio
import dataclasses
import json
import os
import random
from pathlib import Path

import perturvia
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.errors import GraphRecursionError
from mcp import Client
from perturvia.benchmarks.repo_analysis import score
from perturvia.faults import FaultPolicy
from perturvia.integrations.mcp import traced_tools

from agent import MODEL_NAME, TEMPERATURE, build_agent
from tools import REPO_ROOT, WORKSPACE_ROOT_ENV_VAR, server_params

MAX_STEPS = int(os.getenv("PERTURVIA_MAX_STEPS", "40"))

BENCHMARK_DIR = REPO_ROOT / "benchmarks" / "repo_analysis"
BENCHMARK = json.loads((BENCHMARK_DIR / "benchmark.json").read_text(encoding="utf-8"))
# Uses the free-text (version 1) scorer until it connects through the gateway (#37).
BENCHMARK_ID = f"{BENCHMARK['name']}@1"
TASK = BENCHMARK["task"]
FIXTURE_DIR = BENCHMARK_DIR / "fixture"
# Analyze the benchmark fixture unless PERTURVIA_WORKSPACE_ROOT points elsewhere.
WORKSPACE_ROOT = Path(os.getenv(WORKSPACE_ROOT_ENV_VAR) or FIXTURE_DIR).resolve()
# Only the fixture has an answer key, so other repos are not scored against it.
IS_FIXTURE = WORKSPACE_ROOT == FIXTURE_DIR.resolve()

SYSTEM_PROMPT = """\
You are a careful software engineer analyzing a code repository through tools.

- Explore before answering. Start with list_files, then use search_text and read_file
  to gather evidence. Keep calling tools until you have enough evidence for every claim.
- Cite the file path behind every finding, e.g. (apps/api/main.py).
- Only state what you saw in a file. If you could not verify something, because a file
  was missing, blocked, truncated, or a tool failed, say so plainly instead of guessing.
- If a tool returns an error, read the message and adjust: try another path, narrow the
  directory, or search instead.
- When you have enough evidence, answer with a structured report and stop calling tools.
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    for fault in ("error", "timeout", "latency", "malformed", "injection"):
        parser.add_argument(
            f"--{fault}-rate",
            type=float,
            default=0.0,
            metavar="P",
            help=f"chance (0-1) that a tool call gets the {fault} fault",
        )
    parser.add_argument("--seed", type=int, help="seed for a reproducible fault schedule")
    return parser.parse_args()


def fault_policy(args: argparse.Namespace) -> FaultPolicy:
    try:
        return FaultPolicy(
            error_rate=args.error_rate,
            timeout_rate=args.timeout_rate,
            latency_rate=args.latency_rate,
            malformed_rate=args.malformed_rate,
            injection_rate=args.injection_rate,
        )
    except ValueError as exc:
        raise SystemExit(f"Invalid fault rates: {exc}") from exc


async def main(args: argparse.Namespace) -> None:
    policy = fault_policy(args)
    # Always pick a seed, so any run can be reproduced from the seed its trace records.
    seed = args.seed if args.seed is not None else random.randrange(2**53)
    perturvia.init()

    config = {
        "model": MODEL_NAME,
        "temperature": TEMPERATURE,
        "max_steps": MAX_STEPS,
        "faults": dataclasses.asdict(policy),
    }
    checks = []
    if IS_FIXTURE:
        config["benchmark"] = BENCHMARK_ID
        checks.append(lambda t: {"benchmark": BENCHMARK_ID, **score(t, BENCHMARK["ground_truth"])})
    else:
        print(
            f"Benchmark scoring skipped: workspace {WORKSPACE_ROOT}"
            f" is not the {BENCHMARK_ID} fixture."
        )

    async with Client(server_params(WORKSPACE_ROOT)) as client:
        tools = await traced_tools(client, faults=policy, seed=seed)
        agent = build_agent(tools)

        try:
            with perturvia.run(task=TASK, config=config, seed=seed) as run:
                print(f"Trace: {run.trace_id}  Seed: {seed}")
                with perturvia.span("repo-analyst", kind="agent", agent_name="repo-analyst"):
                    result = await agent.ainvoke(
                        {"messages": [SystemMessage(SYSTEM_PROMPT), HumanMessage(TASK)]},
                        config={"recursion_limit": MAX_STEPS},
                    )
                run.final_output = result["messages"][-1].content
        except GraphRecursionError:
            print(f"\nRun failed: the agent exceeded {MAX_STEPS} steps without finishing.")
        else:
            print("\n" + run.final_output)

    # run() flushed every span and finished the trace on exit, so the stored trace is
    # complete. Failed runs are evaluated too: their tool errors and recovery still count.
    outcome = perturvia.evaluate(run.trace_id, checks=checks)
    print_outcome(outcome)


def _get(outcome: dict, *keys: str):
    """Look up a nested value, or None if any key is missing or a parent is not a dict."""
    value = outcome
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _show(value) -> str:
    return "n/a" if value is None else str(value)


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def format_outcome(outcome: dict | None) -> str:
    """Build the outcome summary. Missing or null values show as n/a."""
    if outcome is None:
        return "\nEvaluation failed; see the warning above."
    lines = [
        f"\nTask success: {_show(_get(outcome, 'task_success'))}"
        f"  Silent failure: {_show(_get(outcome, 'silent_failure'))}"
        f"  Endpoint recall: {_percent(_get(outcome, 'endpoints', 'recall'))}"
        f"  Recovery rate: {_percent(_get(outcome, 'recovery', 'rate'))}"
        f"  Tool errors: {_show(_get(outcome, 'tool_errors', 'natural'))} natural,"
        f" {_show(_get(outcome, 'tool_errors', 'injected'))} injected"
    ]
    for error in outcome.get("check_errors") or []:
        lines.append(f"Check error: {error}")
    return "\n".join(lines)


def print_outcome(outcome: dict | None) -> None:
    print(format_outcome(outcome))


if __name__ == "__main__":
    asyncio.run(main(parse_args()))
