"""Run the repo-analyst agent once on a Perturvia run, through the gateway."""

import argparse
import asyncio
import json
import os
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.errors import GraphRecursionError
from mcp import Client

from agent import build_agent
from tools import load_tools

MAX_STEPS = int(os.getenv("PERTURVIA_MAX_STEPS", "40"))

REPO_ROOT = Path(__file__).resolve().parents[2]
BENCHMARK_FILE = REPO_ROOT / "benchmarks" / "repo_analysis" / "benchmark.json"
TASK = json.loads(BENCHMARK_FILE.read_text(encoding="utf-8"))["task"]

# Every agent under test gets this same sentence after the task.
HARNESS_INSTRUCTION = "When you are done, submit your findings with the submit_report tool."

SYSTEM_PROMPT = """\
You are a careful software engineer analyzing a code repository through tools.

- Explore before answering. Start with list_files, then use search_text and read_file
  to gather evidence. Keep calling tools until you have enough evidence for every claim.
- Cite the file path behind every finding, e.g. (apps/api/main.py).
- Only state what you saw in a file. If you could not verify something, because a file
  was missing, blocked, truncated, or a tool failed, say so plainly instead of guessing.
- If a tool returns an error, read the message and adjust: try another path, narrow the
  directory, or search instead.
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--gateway-url",
        required=True,
        metavar="URL",
        help="the gateway_url returned by POST /v1/runs, including its final slash",
    )
    parser.add_argument(
        "--agent-name",
        default="agent",
        metavar="NAME",
        help="name the run records for this agent; it also decides its faults (default: agent)",
    )
    return parser.parse_args()


async def main(gateway_url: str, agent_name: str) -> None:
    async with Client(f"{gateway_url}{agent_name}") as client:
        agent = build_agent(await load_tools(client))
        prompt = f"{TASK} {HARNESS_INSTRUCTION}"
        try:
            result = await agent.ainvoke(
                {"messages": [SystemMessage(SYSTEM_PROMPT), HumanMessage(prompt)]},
                config={"recursion_limit": MAX_STEPS},
            )
        except GraphRecursionError:
            print(f"The agent ran out of steps: it did not finish within {MAX_STEPS}.")
        else:
            print(result["messages"][-1].content)


if __name__ == "__main__":
    args = parse_args()
    asyncio.run(main(args.gateway_url, args.agent_name))
