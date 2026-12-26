"""What happens to a run's repo-tools process when the run ends."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import anyio
import psutil
import pytest
from conftest import FakeApi, process_tree, running_gateway, upstream_processes, wait_until
from mcp import Client
from mcp_types import CallToolResult
from test_submit_report import (
    ACCEPTED,
    READ_FILE,
    RUN_ENDED,
    SUBMIT,
    TOKEN,
    agent_url,
    rejection,
    text,
)

from upstream import (
    UNAVAILABLE_MESSAGE,
    Upstream,
    UpstreamRegistry,
    UpstreamUnavailableError,
)


@pytest.fixture
def run_id(api: FakeApi) -> str:
    return api.add_run(TOKEN)


@pytest.fixture
def upstreams(monkeypatch) -> UpstreamRegistry:
    """The registry the gateway will use. Request it before the gateway."""
    registry = UpstreamRegistry(call_timeout=30)
    monkeypatch.setattr("main.UpstreamRegistry", lambda call_timeout: registry)
    return registry


def assert_exited(processes: list[psutil.Process]) -> None:
    assert processes
    _, alive = psutil.wait_procs(processes, timeout=10)
    assert alive == []


def end_with(gateway: str, tool_call: tuple[str, dict]) -> CallToolResult:
    """Start the run's process, make the call that ends the run, and check it exited."""

    async def go() -> tuple[list[psutil.Process], CallToolResult]:
        async with Client(agent_url(gateway)) as agent:
            await agent.list_tools()
            processes = process_tree()
            return processes, await agent.call_tool(*tool_call)

    processes, result = asyncio.run(go())
    assert_exited(processes)
    return result


def test_accepted_report_stops_the_process(api, run_id, upstreams, capsys):
    with running_gateway() as gateway:
        assert text(end_with(gateway, SUBMIT)) == ACCEPTED
        assert TOKEN not in upstreams._upstreams
        assert upstream_processes() == []  # nothing started a new one
    assert f"Run {run_id} ended" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (rejection(0, "summary: is required"), "The run has ended as failed"),
        ((404, {"detail": "Run not found"}), RUN_ENDED),
        ((409, {"detail": "A report was already accepted"}), "A report was already accepted"),
    ],
    ids=["last-invalid-report", "404", "409"],
)
def test_report_that_ends_the_run_stops_the_process(
    api, run_id, upstreams, gateway, answer, message
):
    api.report_answers = [answer]
    assert message in text(end_with(gateway, SUBMIT))
    assert TOKEN not in upstreams._upstreams
    assert upstream_processes() == []


def test_call_after_the_token_expired_stops_the_process(api, run_id, upstreams, gateway):
    api.runs[TOKEN]["expires_at"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    assert text(end_with(gateway, READ_FILE)) == RUN_ENDED
    assert TOKEN not in upstreams._upstreams
    assert upstream_processes() == []


def test_other_runs_keep_their_process(gateway, run_id):
    async def go() -> None:
        async with Client(f"{gateway}/mcp/run-1/agent-a") as other:
            assert not (await other.call_tool(*READ_FILE)).is_error
            [others_process] = upstream_processes()

            async with Client(agent_url(gateway)) as agent:
                await agent.list_tools()
                assert len(upstream_processes()) == 2
                assert text(await agent.call_tool(*SUBMIT)) == ACCEPTED

            await asyncio.to_thread(wait_until, lambda: upstream_processes() == [others_process])
            assert not (await other.call_tool(*READ_FILE)).is_error

    asyncio.run(go())


@pytest.mark.parametrize(
    "ready_to_stop",
    [lambda: True, lambda: upstream_processes() != []],
    ids=["before-the-process-exists", "while-the-process-starts"],
)
def test_stopping_an_upstream_that_has_not_started(ready_to_stop: Callable[[], bool]):
    async def go() -> None:
        upstream = Upstream(call_timeout=30)
        with anyio.fail_after(15):
            async with anyio.create_task_group() as task_group:
                task_group.start_soon(upstream.run)
                while not ready_to_stop():
                    await anyio.sleep(0.001)
                assert not upstream._started.is_set()
                upstream.stop()
            # The task group only ends once run() has exited.
            with pytest.raises(UpstreamUnavailableError, match=UNAVAILABLE_MESSAGE):
                await upstream.call_tool(*READ_FILE)

    asyncio.run(go())
    assert upstream_processes() == []


def test_stopping_an_unknown_token_does_nothing():
    UpstreamRegistry(call_timeout=30).stop("unknown")


def test_call_in_progress_when_the_run_ends_is_a_tool_error(api, run_id, gateway, monkeypatch):
    call_tool = Upstream.call_tool
    calls = []

    async def record_call(self, name, arguments):
        calls.append(name)
        return await call_tool(self, name, arguments)

    monkeypatch.setattr(Upstream, "call_tool", record_call)

    async def go() -> CallToolResult:
        # Legacy, because in the newer protocol a call first lists the upstream's tools,
        # and that would hang on the suspended process too.
        async with (
            Client(agent_url(gateway), mode="legacy") as agent,
            Client(f"{gateway}/mcp/{TOKEN}/agent-b", mode="legacy") as reporter,
        ):
            await agent.list_tools()
            await reporter.list_tools()
            for process in process_tree():
                process.suspend()  # so the call can't finish before the run ends
            call = asyncio.create_task(agent.call_tool(*READ_FILE))
            await asyncio.to_thread(wait_until, lambda: calls == ["read_file"])
            assert text(await reporter.call_tool(*SUBMIT)) == ACCEPTED
            return await asyncio.wait_for(call, timeout=10)

    result = asyncio.run(go())
    assert (text(result), result.is_error) == (UNAVAILABLE_MESSAGE, True)
    [span] = api.spans(run_id, 1)
    assert span["error_type"] == "upstream_unavailable"
