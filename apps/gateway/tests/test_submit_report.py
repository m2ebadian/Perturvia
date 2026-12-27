"""The submit_report tool: what the agent and the API get, and when a run ends."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx2
import pytest
from conftest import REPORT_SCHEMA, FakeApi, report_result, running_gateway
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp_types import CallToolRequestParams, CallToolResult, ListToolsResult, Tool
from test_gateway import post_initialize

import spans as spans_module
from main import create_mcp_server
from runs import RunRegistry
from spans import SpanSender
from upstream import Upstream, UpstreamRegistry

# Shaped like the API's tokens, so a leak would be noticed.
TOKEN = "abcdEFGH0123_-ijklMNOP4567qrstUVWX89yz_ABCD"
READ_FILE = ("read_file", {"path": "app/main.py"})
REPORT = {"summary": "A bookshop API."}
SUBMIT = ("submit_report", REPORT)

ACCEPTED = "Report accepted. The run is over."
RUN_ENDED = "This run has ended."
UNREACHABLE = "Could not reach Perturvia to submit the report. Try again."


@pytest.fixture
def run_id(api: FakeApi) -> str:
    return api.add_run(TOKEN)


def agent_url(gateway: str) -> str:
    return f"{gateway}/mcp/{TOKEN}/agent-a"


def call(gateway: str, *calls: tuple[str, dict]) -> list[CallToolResult]:
    """Make the calls as one agent, which lists the tools first like real agents do."""

    async def go() -> list[CallToolResult]:
        async with Client(agent_url(gateway)) as agent:
            await agent.list_tools()
            return [await agent.call_tool(*each) for each in calls]

    results = asyncio.run(go())
    assert all(TOKEN not in text(result) for result in results)
    return results


def text(result: CallToolResult) -> str:
    return result.content[0].text


def rejection(attempts_left: int, *errors: str) -> tuple[int, dict]:
    status = "running" if attempts_left else "failed"
    return 200, report_result(
        accepted=False, status=status, errors=errors, attempts_left=attempts_left
    )


def assert_forgotten(gateway: str, api: FakeApi) -> None:
    """The next request asks the API again instead of using the stored run."""
    connects = len(api.connects)
    post_initialize(agent_url(gateway))
    assert len(api.connects) == connects + 1


def assert_kept(gateway: str, api: FakeApi) -> None:
    connects = len(api.connects)
    assert post_initialize(agent_url(gateway)).status_code == 200
    assert len(api.connects) == connects


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_is_listed_with_the_runs_report_schema(gateway, run_id, mode):
    async def go() -> ListToolsResult:
        async with Client(agent_url(gateway), mode=mode) as agent:
            return await agent.list_tools()

    [tool] = [tool for tool in asyncio.run(go()).tools if tool.name == "submit_report"]
    assert tool.input_schema == REPORT_SCHEMA
    assert tool.description


def test_is_only_on_the_last_page_and_replaces_the_upstreams(run_id, monkeypatch, capsys):
    pages = {
        None: ListToolsResult(
            tools=[Tool(name="submit_report", input_schema={"type": "object"})], next_cursor="2"
        ),
        "2": ListToolsResult(tools=[Tool(name="other", input_schema={"type": "object"})]),
    }

    async def list_page(self, cursor=None):
        return pages[cursor]

    monkeypatch.setattr(Upstream, "list_tools", list_page)

    async def go(gateway: str) -> list[ListToolsResult]:
        async with Client(agent_url(gateway)) as agent:
            return [await agent.list_tools(cursor=cursor) for cursor in pages]

    with running_gateway() as gateway:
        first, last = asyncio.run(go(gateway))
    assert first.tools == []
    assert [tool.name for tool in last.tools] == ["other", "submit_report"]
    assert last.tools[1].input_schema == REPORT_SCHEMA
    assert "Replaced the upstream's own submit_report tool" in capsys.readouterr().err


def test_accepted_report_ends_the_run(gateway, api, run_id):
    async def go() -> CallToolResult:
        async with Client(agent_url(gateway)) as agent:
            await agent.list_tools()
            for _ in range(2):
                await agent.call_tool(*READ_FILE)
            result = await agent.call_tool(*SUBMIT)
            with pytest.raises(MCPError):
                await agent.call_tool(*READ_FILE)
            return result

    result = asyncio.run(go())
    assert (text(result), result.is_error) == (ACCEPTED, False)
    assert api.reports == [
        {"token": TOKEN, "agent_name": "agent-a", "report": REPORT, "tool_calls": 2}
    ]
    # Only the two tool calls. The report was sent after them and is not a span.
    assert [span["name"] for span in api.spans(run_id, 2)] == ["read_file", "read_file"]

    # The client hides the body of the 404, so look at it directly.
    response = post_initialize(agent_url(gateway))
    assert (response.status_code, response.text) == (404, "Run not found")


def test_session_can_be_closed_after_the_run_ended(gateway, api, run_id):
    # Sent by hand, because the MCP client hides the answer to its DELETE.
    url = agent_url(gateway)
    session_id = post_initialize(url).headers["Mcp-Session-Id"]
    headers = {
        "Accept": "application/json, text/event-stream",
        "Mcp-Session-Id": session_id,
    }
    initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    httpx2.post(url, headers=headers, json=initialized)
    params = {"name": "submit_report", "arguments": REPORT}
    submit = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": params}
    assert ACCEPTED in httpx2.post(url, headers=headers, json=submit).text
    connects = len(api.connects)

    response = httpx2.delete(url, headers=headers)

    assert (response.status_code, response.text) == (204, "")
    assert len(api.connects) == connects


def test_rejected_report_does_not_change_the_faults(gateway, api):
    calls = 8

    def faults(token: str, *, report_after: int | None) -> list[str | None]:
        run_id = api.add_run(token, seed=7, error_rate=0.5)
        api.report_answers = [rejection(4, "summary: wrong")]

        async def go() -> None:
            async with Client(f"{gateway}/mcp/{token}/agent-a") as agent:
                for number in range(calls):
                    if number == report_after:
                        assert (await agent.call_tool(*SUBMIT)).is_error
                    await agent.call_tool(*READ_FILE)

        asyncio.run(go())
        return [span["fault"] and span["fault"]["type"] for span in api.spans(run_id, calls)]

    plain = faults("plain", report_after=None)
    assert faults("reporting", report_after=3) == plain
    assert len(api.reports) == 1
    assert set(plain[3:]) == {None, "error"}  # so a shifted pattern would show


def test_rejected_report_can_be_fixed(gateway, api, run_id):
    api.report_answers = [rejection(4, "endpoints: is required", "summary: is too long")]
    rejected, read, accepted = call(gateway, SUBMIT, READ_FILE, SUBMIT)
    assert rejected.is_error
    assert "endpoints: is required" in text(rejected)
    assert "summary: is too long" in text(rejected)
    assert "Attempts left: 4" in text(rejected)
    assert not read.is_error
    assert text(accepted) == ACCEPTED
    assert len(api.connects) == 1


def test_last_rejected_report_ends_the_run(gateway, api, run_id):
    api.report_answers = [rejection(0, "summary: is required")]
    [result] = call(gateway, SUBMIT)
    assert result.is_error
    assert "summary: is required" in text(result)
    assert "The run has ended as failed" in text(result)
    assert_forgotten(gateway, api)


def test_report_on_an_ended_run(gateway, api, run_id):
    api.report_answers = [(404, {"detail": "Run not found"})]
    [result] = call(gateway, SUBMIT)
    assert (text(result), result.is_error) == (RUN_ENDED, True)
    assert_forgotten(gateway, api)


def test_different_report_after_an_accepted_one(gateway, api, run_id):
    api.report_answers = [(409, {"detail": "A report was already accepted"})]
    [result] = call(gateway, SUBMIT)
    assert result.is_error
    assert "A report was already accepted" in text(result)
    assert_forgotten(gateway, api)


@pytest.mark.parametrize(
    "answer",
    [
        (500, {}),
        (422, {"detail": [{"input": {"token": TOKEN}}]}),  # as FastAPI repeats the request
        (200, {}),
        (409, {}),
    ],
)
def test_unusable_answer_keeps_the_run(gateway, api, run_id, answer):
    api.report_answers = [answer]
    [result] = call(gateway, SUBMIT)
    assert (text(result), result.is_error) == (UNREACHABLE, True)
    assert_kept(gateway, api)


def test_unreachable_api_keeps_the_run(gateway, api, run_id):
    async def go() -> list[CallToolResult]:
        async with Client(agent_url(gateway)) as agent:
            await agent.list_tools()
            api.stop()
            return [await agent.call_tool(*each) for each in (SUBMIT, READ_FILE)]

    report, read = asyncio.run(go())
    assert (text(report), report.is_error) == (UNREACHABLE, True)
    assert not read.is_error


def test_report_with_a_number_json_cannot_represent_is_not_sent(gateway, api, run_id):
    # Sent by hand, because the MCP client would turn the number into null.
    params = {"name": "submit_report", "arguments": {"summary": float("inf")}}
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})

    async def go() -> httpx2.Response:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        async with httpx2.AsyncClient(headers=headers) as client:
            session = await asyncio.to_thread(post_initialize, agent_url(gateway))
            client.headers["Mcp-Session-Id"] = session.headers["Mcp-Session-Id"]
            initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
            await client.post(agent_url(gateway), json=initialized)
            return await client.post(agent_url(gateway), content=body)

    answer = asyncio.run(go()).text
    assert "a number JSON can't represent" in answer
    assert '"isError":true' in answer
    assert api.reports == []
    assert_kept(gateway, api)


def test_report_is_sent_after_earlier_spans(gateway, api, run_id):
    api.spans_delay = 0.5
    *_, result = call(gateway, READ_FILE, READ_FILE, SUBMIT)
    assert text(result) == ACCEPTED
    api.spans(run_id, 2)  # wait for them, or late spans would go unnoticed
    assert api.requests[-1] == "/v1/runs/report"


def test_report_does_not_wait_forever_for_spans(api, run_id, monkeypatch, capsys):
    monkeypatch.setattr(spans_module, "REPORT_WAIT_S", 0.2)
    monkeypatch.setattr(spans_module, "BATCH_WAIT_S", 60)
    with running_gateway() as gateway:
        _, result = call(gateway, READ_FILE, SUBMIT)
        assert text(result) == ACCEPTED
        assert api.reports[0]["tool_calls"] == 1
        assert api.batches == []
    assert "Submitting a report before all spans were sent" in capsys.readouterr().err


def test_calls_are_numbered_from_next_sequence(gateway, api, run_id):
    api.runs[TOKEN]["next_sequence"] = 5
    call(gateway, READ_FILE, SUBMIT)
    [span] = api.spans(run_id, 1)
    assert span["sequence"] == 5
    assert api.reports[0]["tool_calls"] == 6


@pytest.mark.parametrize("tool_call", [READ_FILE, SUBMIT])
def test_call_after_the_token_expired(gateway, api, run_id, tool_call):
    api.runs[TOKEN]["expires_at"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    [result] = call(gateway, tool_call)
    assert (text(result), result.is_error) == (RUN_ENDED, True)
    assert api.reports == []
    assert_forgotten(gateway, api)


class TestForgottenAfterTheConnectCheck:
    """Call the handlers directly, because the race is hard to time over HTTP."""

    def handle(self, method: str, params: CallToolRequestParams | None) -> CallToolResult:
        async def go() -> CallToolResult:
            async with httpx2.AsyncClient() as api:
                runs = RunRegistry(api)
                server = create_mcp_server(runs, UpstreamRegistry(1), SpanSender(api))
                path_params = {"run_token": TOKEN, "agent_name": "agent-a"}
                context = SimpleNamespace(request=SimpleNamespace(path_params=path_params))
                return await server.get_request_handler(method).handler(context, params)

        return asyncio.run(go())

    @pytest.mark.parametrize("tool_call", [READ_FILE, SUBMIT])
    def test_call_is_a_tool_error(self, tool_call):
        name, arguments = tool_call
        params = CallToolRequestParams(name=name, arguments=arguments)
        result = self.handle("tools/call", params)
        assert (text(result), result.is_error) == (RUN_ENDED, True)

    def test_listing_is_an_mcp_error(self):
        with pytest.raises(MCPError, match=RUN_ENDED):
            self.handle("tools/list", None)
