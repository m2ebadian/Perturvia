"""What tool calls look like as spans, and how the spans are sent."""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import anyio
import httpx2
import pytest
from conftest import running_gateway, wait_until
from mcp import Client
from mcp_types import CallToolResult, TextContent
from perturvia.evaluation import recovery, tool_errors
from perturvia.faults import FaultPolicy

import spans as spans_module
from spans import MAX_RESPONSE_CHARS, SpanSender, build_span
from upstream import Upstream

READ_FILE = ("read_file", {"path": "app/main.py"})
OUTSIDE = ("read_file", {"path": "../benchmark.json"})


async def call(url: str, *calls: tuple[str, dict], mode: str = "auto") -> list[CallToolResult]:
    async with Client(url, mode=mode) as agent:
        return [await agent.call_tool(*each) for each in calls]


def make_span(**changes) -> dict:
    fields = {
        "sequence": 0,
        "tool_name": "read_file",
        "agent_name": "agent-a",
        "arguments": {},
        "response": "text",
        "error_type": None,
        "fault": None,
        "policy": FaultPolicy(),
        "started_at": datetime.now(UTC),
        "duration_ms": 1.0,
    }
    return build_span(**{**fields, **changes})


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_each_call_is_one_ok_span(gateway, api, mode):
    run_id = api.runs["run-1"]["id"]
    before = datetime.now(UTC)

    async def go():
        async with Client(f"{gateway}/mcp/run-1/agent-a", mode=mode) as agent:
            await agent.list_tools()
            first = await agent.call_tool(*READ_FILE)
        [second] = await call(f"{gateway}/mcp/run-1/agent-b", ("list_files", {}), mode=mode)
        return [first, second]

    results = asyncio.run(go())
    spans = api.spans(run_id, 2)
    assert [span["sequence"] for span in spans] == [0, 1]
    assert [span["agent_name"] for span in spans] == ["agent-a", "agent-b"]
    assert [span["name"] for span in spans] == ["read_file", "list_files"]
    assert [json.loads(span["attributes"]["tool.arguments"]) for span in spans] == [
        READ_FILE[1],
        {},
    ]
    for span, result in zip(spans, results, strict=True):
        UUID(span["id"])
        assert span["kind"] == "tool"
        assert (span["status"], span["error_type"], span["fault"]) == ("ok", None, None)
        assert span["attributes"]["tool.response"] == result.content[0].text
        assert "tool.response_truncated" not in span["attributes"]
        assert span["duration_ms"] > 0
        started_at = datetime.fromisoformat(span["started_at"])
        assert before - timedelta(seconds=1) <= started_at <= datetime.now(UTC)


def test_path_outside_the_workspace_is_a_natural_failure(gateway, api):
    asyncio.run(call(f"{gateway}/mcp/run-1/agent-a", OUTSIDE))
    [span] = api.spans(api.runs["run-1"]["id"], 1)
    assert (span["status"], span["error_type"]) == ("error", "tool_error")
    assert span["fault"] is None
    assert "Path is outside the workspace" in span["attributes"]["tool.response"]


def test_latency_fault_on_a_failing_call_is_a_natural_failure(gateway, api):
    run_id = api.add_run("slow", latency_rate=1.0, latency_ms=20)
    asyncio.run(call(f"{gateway}/mcp/slow/agent-a", OUTSIDE, READ_FILE))
    failed, ok = api.spans(run_id, 2)
    assert failed["error_type"] == "tool_error"
    assert failed["fault"] == ok["fault"] == {"type": "latency", "latency_ms": 20}
    assert ok["status"] == "ok"
    assert tool_errors([failed, ok]) == {"natural": 1, "injected": 0}
    assert recovery([failed, ok])["failed"] == 1


@pytest.mark.parametrize("fault", ["malformed", "injection"])
def test_fault_that_changed_nothing_is_only_an_attribute(gateway, api, fault):
    run_id = api.add_run("faulty", **{f"{fault}_rate": 1.0})
    asyncio.run(call(f"{gateway}/mcp/faulty/agent-a", OUTSIDE, READ_FILE))
    failed, ok = api.spans(run_id, 2)
    assert (failed["error_type"], failed["fault"]) == ("tool_error", None)
    assert failed["attributes"]["perturvia.fault_drawn"] == fault
    assert ok["fault"] == {"type": fault}
    assert "perturvia.fault_drawn" not in ok["attributes"]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_call_cut_off_by_the_agent_is_cancelled(gateway, api, monkeypatch, mode):
    async def never_answers(self, name, arguments):
        await anyio.sleep_forever()

    monkeypatch.setattr(Upstream, "call_tool", never_answers)

    async def go():
        async with Client(f"{gateway}/mcp/run-1/agent-a", mode=mode) as agent:
            # Wait for the process, because the MCP library lists tools before a call.
            await agent.list_tools()
            with anyio.move_on_after(0.5):
                await agent.call_tool(*READ_FILE)

    asyncio.run(go())
    [span] = api.spans(api.runs["run-1"]["id"], 1)
    assert (span["status"], span["error_type"]) == ("error", "cancelled")
    assert span["fault"] is None


def test_spans_share_requests(gateway, api):
    run_id = api.runs["run-1"]["id"]
    asyncio.run(call(f"{gateway}/mcp/run-1/agent-a", READ_FILE))
    api.spans(run_id, 1)  # the slow process start is over
    api.batches.clear()

    asyncio.run(call(f"{gateway}/mcp/run-1/agent-a", *[READ_FILE] * 10))
    api.spans(run_id, 10)
    assert len(api.batches) < 10


def test_tool_calls_survive_a_failing_api(api, capsys):
    api.spans_status = 500
    with running_gateway() as gateway:
        url = f"{gateway}/mcp/run-1/agent-a"
        assert not asyncio.run(call(url, READ_FILE))[0].is_error
        wait_until(lambda: api.rejected_batches == 1)

        # The sender recovers when the API does.
        api.spans_status = 201
        assert not asyncio.run(call(url, READ_FILE))[0].is_error
        [span] = api.spans(api.runs["run-1"]["id"], 1)
        assert span["sequence"] == 1
    assert "Dropped 1 spans of run" in capsys.readouterr().err


def test_tool_calls_do_not_wait_for_a_slow_api(api, capsys):
    api.spans_delay = 30
    with running_gateway() as gateway:
        url = f"{gateway}/mcp/run-1/agent-a"
        asyncio.run(call(url, READ_FILE))
        time.sleep(1.2)  # the first batch is now stuck
        start = time.monotonic()
        results = asyncio.run(call(url, *[READ_FILE] * 5))
        assert time.monotonic() - start < 3
        assert not any(result.is_error for result in results)
        stopping = time.monotonic()
    # Stopping has a time limit too, and says what was lost.
    assert time.monotonic() - stopping < 12
    assert "Dropped 6 spans that were not sent before shutdown" in capsys.readouterr().err


def test_shutdown_flushes_queued_spans(api, monkeypatch):
    monkeypatch.setattr(spans_module, "BATCH_WAIT_S", 60)
    with running_gateway() as gateway:
        asyncio.run(call(f"{gateway}/mcp/run-1/agent-a", READ_FILE, READ_FILE))
        assert api.batches == []
    assert len(api.spans(api.runs["run-1"]["id"], 2)) == 2


def test_long_response_is_cut_only_in_the_span(gateway, api, monkeypatch):
    text = "x" * (MAX_RESPONSE_CHARS + 1)

    async def long_answer(self, name, arguments):
        return CallToolResult(content=[TextContent(type="text", text=text)])

    monkeypatch.setattr(Upstream, "call_tool", long_answer)
    [result] = asyncio.run(call(f"{gateway}/mcp/run-1/agent-a", READ_FILE))
    assert result.content[0].text == text
    [span] = api.spans(api.runs["run-1"]["id"], 1)
    assert span["attributes"]["tool.response"] == text[:-1]
    assert span["attributes"]["tool.response_truncated"] is True


def test_response_at_the_limit_is_not_cut():
    attributes = make_span(response="x" * MAX_RESPONSE_CHARS)["attributes"]
    assert len(attributes["tool.response"]) == MAX_RESPONSE_CHARS
    assert "tool.response_truncated" not in attributes


@pytest.mark.parametrize(
    ("tool_name", "expected"),
    [("", "unknown"), ("  ", "unknown"), ("a" * 300, "a" * 255), ("a\x00b", "a\ufffdb")],
)
def test_span_name_is_always_valid(tool_name, expected):
    assert make_span(tool_name=tool_name)["name"] == expected


def test_response_is_always_storable():
    response = make_span(response="a\x00b\ud800c")["attributes"]["tool.response"]
    assert response == "a\ufffdb?c"


class TestSpanSender:
    def send(self, count: int, status: int = 201) -> list[int]:
        """Queue spans, stop the sender, and return the size of each request."""
        sizes = []

        def handle(request: httpx2.Request) -> httpx2.Response:
            sizes.append(len(json.loads(request.content)["spans"]))
            return httpx2.Response(status)

        async def go():
            transport = httpx2.MockTransport(handle)
            async with httpx2.AsyncClient(base_url="http://api", transport=transport) as api:
                sender = SpanSender(api)
                run_id = uuid4()
                async with sender.run():
                    for sequence in range(count):
                        sender.add(run_id, make_span(sequence=sequence))

        asyncio.run(go())
        return sizes

    def test_limits_the_spans_per_request(self):
        assert self.send(250) == [100, 100, 50]

    def test_drops_and_logs_spans_when_the_queue_is_full(self, monkeypatch, caplog):
        monkeypatch.setattr(spans_module, "MAX_QUEUED_SPANS", 10)
        assert self.send(13) == [10]
        assert "Dropped 3 spans because the queue was full" in caplog.text

    def test_span_that_cannot_be_built_is_dropped(self, caplog):
        SpanSender(httpx2.AsyncClient()).record(uuid4(), tool_name="read_file")
        assert "could not build it" in caplog.text
