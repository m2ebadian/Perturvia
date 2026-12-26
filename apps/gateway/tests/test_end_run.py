"""What happens to a run's repo-tools process when the run ends, and how the
gateway notices runs the API ended."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import anyio
import psutil
import pytest
from conftest import FakeApi, process_tree, running_gateway, upstream_processes, wait_until
from mcp import Client
from mcp_types import CallToolResult
from test_gateway import post_initialize
from test_submit_report import (
    ACCEPTED,
    READ_FILE,
    RUN_ENDED,
    SUBMIT,
    TOKEN,
    agent_url,
    assert_kept,
    call,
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


class TestRunChecks:
    @pytest.fixture(autouse=True)
    def short_interval(self, monkeypatch) -> None:
        monkeypatch.setattr("main.RUN_CHECK_INTERVAL_S", 0.05)

    def wait_for_checks(self, api: FakeApi, count: int) -> None:
        """Wait until the API has received this many more checks."""
        target = len(api.status_checks) + count
        wait_until(lambda: len(api.status_checks) >= target)

    @pytest.mark.parametrize("answer", ["no_report", "404"])
    def test_run_the_api_ended_is_ended(self, api, run_id, upstreams, gateway, answer):
        call(gateway, READ_FILE)
        processes = process_tree()
        if answer == "404":
            del api.runs[TOKEN]
        else:
            api.runs[TOKEN]["status"] = answer

        assert_exited(processes)
        assert TOKEN not in upstreams._upstreams
        response = post_initialize(agent_url(gateway))
        assert (response.status_code, response.text) == (404, "Run not found")
        assert upstream_processes() == []

    @pytest.mark.parametrize("status", ["running", "pending"])
    def test_active_run_is_kept(self, api, run_id, gateway, status):
        api.runs[TOKEN]["status"] = status
        call(gateway, READ_FILE)
        processes = upstream_processes()
        self.wait_for_checks(api, 3)
        assert_kept(gateway, api)
        assert upstream_processes() == processes != []

    def test_run_is_kept_when_the_api_answers_500(self, api, run_id, gateway):
        call(gateway, READ_FILE)
        processes = process_tree()
        api.status_answer = (500, {})
        self.wait_for_checks(api, 3)
        assert_kept(gateway, api)
        assert all(process.is_running() for process in processes)

        # Later checks still work.
        api.status_answer = (200, {"status": "no_report"})
        assert_exited(processes)

    def test_run_is_kept_when_the_api_is_unreachable(self, api, run_id, capsys):
        output = ""

        def failed_checks() -> int:
            nonlocal output
            output += capsys.readouterr().err
            return output.count(f"Could not reach the API to check run {run_id}")

        with running_gateway() as gateway:
            call(gateway, READ_FILE)
            processes = upstream_processes()
            api.stop()
            wait_until(lambda: failed_checks() >= 2, timeout=20)
            assert_kept(gateway, api)
            assert upstream_processes() == processes != []

    def test_unexpected_error_is_logged_and_checks_go_on(
        self, api, run_id, gateway, monkeypatch, caplog
    ):
        async def fail(self, run_token):
            raise RuntimeError("unexpected")

        call(gateway, READ_FILE)
        processes = process_tree()
        with monkeypatch.context() as patch:
            patch.setattr("runs.RunRegistry.request_status", fail)
            wait_until(lambda: caplog.text.count(f"Could not check run {run_id}") >= 2)
        assert "Traceback" in caplog.text
        assert "RuntimeError: unexpected" in caplog.text
        assert_kept(gateway, api)

        api.runs[TOKEN]["status"] = "no_report"
        assert_exited(processes)

    def test_token_is_only_in_the_request_body(self, api, run_id, gateway, caplog):
        call(gateway, READ_FILE)
        for answer, log_message in [
            ((500, {"token": TOKEN}), f"The API answered a check of run {run_id} with 500"),
            ((200, {"token": TOKEN}), f"answer to a check of run {run_id} is not usable"),
            ((404, {"token": TOKEN}), f"Run {run_id} ended"),
        ]:
            api.status_answer = answer
            wait_until(lambda message=log_message: message in caplog.text)

        # caplog sees the text before the gateway's formatter masks tokens. The access
        # log is left out, because it shows the agent's own URL.
        records = [record for record in caplog.records if record.name != "uvicorn.access"]
        assert all(TOKEN not in record.getMessage() for record in records)
        assert api.status_checks
        assert all(check == {"token": TOKEN} for check in api.status_checks)
        assert all(TOKEN not in head for head in api.request_heads)
