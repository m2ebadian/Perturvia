import asyncio
import json

import httpx2
import psutil
import pytest
from conftest import running_gateway, upstream_processes
from mcp import Client
from mcp.shared.exceptions import MCPError

from main import (
    API_URL_ENV_VAR,
    CALL_TIMEOUT_ENV_VAR,
    DEFAULT_CALL_TIMEOUT_S,
    HOST_ENV_VAR,
    load_api_url,
    load_call_timeout,
    load_host,
)
from upstream import FIXTURE_DIR, TIMEOUT_MESSAGE, UNAVAILABLE_MESSAGE, server_params

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


def post_initialize(url: str, **headers: str) -> httpx2.Response:
    accept = "application/json, text/event-stream"
    return httpx2.post(url, json=INITIALIZE, headers={"Accept": accept, **headers})


def kill_tree(process: psutil.Process) -> None:
    """Kill a process and its children (`uv run` starts Python as a child)."""
    tree = [*process.children(recursive=True), process]
    for member in tree:
        try:
            member.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(tree, timeout=10)


# Claude Code and other current clients use the older initialize handshake, and
# the SDK's client prefers the newer protocol, so test both.
@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_lists_the_upstream_tools_plus_submit_report(gateway, mode):
    async def go():
        async with Client(server_params()) as direct:
            expected = await direct.list_tools()
        async with Client(f"{gateway}/mcp/test-run/agent-a", mode=mode) as agent:
            actual = await agent.list_tools()
        *upstream_tools, submit_report = actual.tools
        assert {tool.name for tool in upstream_tools} == {"list_files", "read_file", "search_text"}
        assert upstream_tools == expected.tools
        assert submit_report.name == "submit_report"

    asyncio.run(go())


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_read_file_returns_the_file_contents(gateway, mode):
    async def go():
        async with Client(f"{gateway}/mcp/test-run/agent-a", mode=mode) as agent:
            result = await agent.call_tool("read_file", {"path": "app/main.py"})
        assert not result.is_error
        assert json.loads(result.content[0].text) == {
            "path": "app/main.py",
            "content": (FIXTURE_DIR / "app/main.py").read_bytes().decode(),
            "truncated": False,
        }

    asyncio.run(go())


def test_path_outside_the_workspace_is_a_tool_error(gateway):
    async def go():
        async with Client(f"{gateway}/mcp/test-run/agent-a") as agent:
            result = await agent.call_tool("read_file", {"path": "../benchmark.json"})
            assert result.is_error
            assert "Path is outside the workspace" in result.content[0].text

            result = await agent.call_tool("read_file", {"path": "app/main.py"})
            assert not result.is_error

    asyncio.run(go())


def test_agents_share_one_process_per_run_token(api):
    async def list_tools(url: str) -> None:
        async with Client(url) as agent:
            await agent.list_tools()

    async def go(gateway: str) -> None:
        await asyncio.gather(
            list_tools(f"{gateway}/mcp/run-1/agent-a"),
            list_tools(f"{gateway}/mcp/run-1/agent-b"),
        )
        first = upstream_processes()
        assert len(first) == 1

        await list_tools(f"{gateway}/mcp/run-2/agent-a")
        both = upstream_processes()
        assert len(both) == 2
        assert first[0] in both

    with running_gateway() as gateway:
        asyncio.run(go(gateway))
        tree = [p for up in upstream_processes() for p in [up, *up.children(recursive=True)]]
        assert len(tree) >= 2

    _, alive = psutil.wait_procs(tree, timeout=5)
    assert alive == []


@pytest.mark.parametrize("name", ["bad%20name!", "a" * 65, "caf%C3%A9", "agent%0A"])
def test_invalid_agent_name_is_rejected(gateway, name):
    assert post_initialize(f"{gateway}/mcp/test-run/{name}").status_code == 404
    assert upstream_processes() == []


@pytest.mark.parametrize("name", ["a", "Agent_1-b", "a" * 64])
def test_valid_agent_name_is_accepted(gateway, name):
    assert post_initialize(f"{gateway}/mcp/test-run/{name}").status_code == 200


def test_foreign_host_is_rejected_without_starting_a_run(gateway, api):
    response = post_initialize(f"{gateway}/mcp/test-run/agent-a", Host="evil.example:8100")
    assert response.status_code == 421
    assert upstream_processes() == []
    assert api.connects == []


def test_killed_upstream_only_breaks_its_own_run(gateway, api):
    async def go():
        read_file = ("read_file", {"path": "app/main.py"})
        async with Client(f"{gateway}/mcp/run-1/agent-a") as broken:
            assert not (await broken.call_tool(*read_file)).is_error
            [process] = upstream_processes()

            async with Client(f"{gateway}/mcp/run-2/agent-a") as healthy:
                assert not (await healthy.call_tool(*read_file)).is_error

                kill_tree(process)

                # Twice, because a crashed upstream must not be restarted.
                for _ in range(2):
                    result = await broken.call_tool(*read_file)
                    assert result.is_error
                    assert result.content[0].text == UNAVAILABLE_MESSAGE
                with pytest.raises(MCPError, match=UNAVAILABLE_MESSAGE):
                    await broken.list_tools(cache_mode="bypass")

                assert not (await healthy.call_tool(*read_file)).is_error
        async with Client(f"{gateway}/mcp/run-3/agent-a") as new:
            assert not (await new.call_tool(*read_file)).is_error

    asyncio.run(go())
    spans = api.spans(api.runs["run-1"]["id"], 3)
    assert [span["error_type"] for span in spans] == [None] + ["upstream_unavailable"] * 2
    assert all(span["fault"] is None for span in spans)


def test_slow_upstream_is_a_tool_error(api, monkeypatch):
    # Far shorter than starting the process takes.
    monkeypatch.setenv(CALL_TIMEOUT_ENV_VAR, "0.01")

    async def go(gateway: str) -> None:
        async with Client(f"{gateway}/mcp/test-run/agent-a", mode="legacy") as agent:
            result = await agent.call_tool("read_file", {"path": "app/main.py"})
        assert result.is_error
        assert result.content[0].text == TIMEOUT_MESSAGE

    with running_gateway() as gateway:
        asyncio.run(go(gateway))
    [span] = api.spans(api.runs["test-run"]["id"], 1)
    assert (span["status"], span["error_type"]) == ("error", "gateway_timeout")
    assert span["fault"] is None


class TestLoadApiUrl:
    def test_defaults_to_localhost(self, monkeypatch):
        monkeypatch.delenv(API_URL_ENV_VAR, raising=False)
        assert load_api_url() == "http://localhost:8000"

    def test_reads_the_environment_variable(self, monkeypatch):
        monkeypatch.setenv(API_URL_ENV_VAR, "http://api:8000")
        assert load_api_url() == "http://api:8000"


class TestLoadHost:
    def test_defaults_to_localhost(self, monkeypatch):
        monkeypatch.delenv(HOST_ENV_VAR, raising=False)
        assert load_host() == "127.0.0.1"

    @pytest.mark.parametrize("value", ["", "  "])
    def test_blank_uses_localhost(self, monkeypatch, value):
        monkeypatch.setenv(HOST_ENV_VAR, value)
        assert load_host() == "127.0.0.1"

    def test_reads_the_environment_variable(self, monkeypatch):
        monkeypatch.setenv(HOST_ENV_VAR, "0.0.0.0")
        assert load_host() == "0.0.0.0"


class TestLoadCallTimeout:
    def test_defaults_to_30_seconds(self, monkeypatch):
        monkeypatch.delenv(CALL_TIMEOUT_ENV_VAR, raising=False)
        assert load_call_timeout() == DEFAULT_CALL_TIMEOUT_S == 30

    def test_reads_the_environment_variable(self, monkeypatch):
        monkeypatch.setenv(CALL_TIMEOUT_ENV_VAR, "2.5")
        assert load_call_timeout() == 2.5

    @pytest.mark.parametrize("value", ["abc", "0", "-1", "nan", "inf"])
    def test_rejects_invalid_values(self, monkeypatch, value):
        monkeypatch.setenv(CALL_TIMEOUT_ENV_VAR, value)
        with pytest.raises(RuntimeError, match=CALL_TIMEOUT_ENV_VAR):
            load_call_timeout()
