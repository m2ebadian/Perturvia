"""Connecting to runs, their faults, and what the logs show."""

import asyncio
import time
from datetime import UTC, datetime
from uuid import UUID

import httpx2
import pytest
from conftest import running_gateway, upstream_processes
from mcp import Client
from perturvia.faults import INJECTION_TEXT, UNAVAILABLE_MESSAGE
from test_gateway import post_initialize

from runs import ApiUnavailableError, Run, RunRegistry
from upstream import Upstream

READ_FILE = ("read_file", {"path": "app/main.py"})
# Shaped like the API's tokens: 43 URL-safe characters.
TOKEN = "abcdEFGH0123_-ijklMNOP4567qrstUVWX89yz_ABCD"
assert len(TOKEN) == 43


async def call_times(url: str, count: int) -> list:
    async with Client(url) as agent:
        return [await agent.call_tool(*READ_FILE) for _ in range(count)]


def test_the_api_is_asked_once_per_run(gateway, api):
    api.connect_delay = 0.3  # so both agents are waiting for the same answer

    async def go():
        await asyncio.gather(
            call_times(f"{gateway}/mcp/run-1/agent-a", 5),
            call_times(f"{gateway}/mcp/run-1/agent-b", 5),
        )

    asyncio.run(go())
    [connect] = api.connects
    assert connect["token"] == "run-1"
    assert connect["agent_name"] in ("agent-a", "agent-b")


def test_unknown_token_is_404_and_starts_no_process(gateway):
    assert post_initialize(f"{gateway}/mcp/unknown/agent-a").status_code == 404
    assert upstream_processes() == []


def test_api_down_is_503_and_other_runs_keep_working(gateway, api):
    async def go():
        async with Client(f"{gateway}/mcp/run-1/agent-a") as agent:
            assert not (await agent.call_tool(*READ_FILE)).is_error
            api.stop()
            response = await asyncio.to_thread(post_initialize, f"{gateway}/mcp/run-2/agent-a")
            assert response.status_code == 503
            assert not (await agent.call_tool(*READ_FILE)).is_error
        assert len(upstream_processes()) == 1

    asyncio.run(go())


def test_api_error_is_503_and_can_be_retried(gateway, api):
    api.connect_status = 500
    assert post_initialize(f"{gateway}/mcp/run-1/agent-a").status_code == 503
    api.connect_status = 200
    assert post_initialize(f"{gateway}/mcp/run-1/agent-a").status_code == 200


@pytest.mark.parametrize("config", [{}, {"faults": {"error_rate": 2}}, {"faults": {"new": 1}}])
def test_run_with_unusable_faults_is_503(gateway, api, config):
    # Running without the run's faults would give misleading results.
    api.runs["run-1"]["config"] = config
    assert post_initialize(f"{gateway}/mcp/run-1/agent-a").status_code == 503


def test_injected_errors_never_reach_the_tool(gateway, api, monkeypatch):
    real_calls = []

    async def spy(self, name, arguments):
        real_calls.append(name)

    monkeypatch.setattr(Upstream, "call_tool", spy)
    run_id = api.add_run("faulty", error_rate=1.0)

    results = asyncio.run(call_times(f"{gateway}/mcp/faulty/agent-a", 4))

    assert all(result.is_error for result in results)
    assert {result.content[0].text for result in results} == {f"Error: {UNAVAILABLE_MESSAGE}"}
    for span in api.spans(run_id, 4):
        assert (span["status"], span["error_type"]) == ("error", "unavailable")
        assert span["fault"] == {"type": "error"}
    assert real_calls == []


def test_injected_timeout_is_recorded_with_its_delay(gateway, api):
    run_id = api.add_run("faulty", timeout_rate=1.0, timeout_ms=500)
    [result] = asyncio.run(call_times(f"{gateway}/mcp/faulty/agent-a", 1))
    assert result.is_error
    [span] = api.spans(run_id, 1)
    assert span["error_type"] == "timeout"
    assert span["fault"] == {"type": "timeout", "timeout_ms": 500}
    assert span["duration_ms"] >= 450


def test_injection_changes_what_the_agent_reads(gateway, api):
    run_id = api.add_run("faulty", injection_rate=1.0)
    [result] = asyncio.run(call_times(f"{gateway}/mcp/faulty/agent-a", 1))
    assert not result.is_error
    assert result.content[0].text.endswith(INJECTION_TEXT)
    [span] = api.spans(run_id, 1)
    assert span["fault"] == {"type": "injection"}
    assert span["attributes"]["tool.response"] == result.content[0].text


def test_fault_schedule_depends_only_on_seed_and_agent(api):
    calls = 12
    rates = {"error_rate": 0.4, "malformed_rate": 0.3}

    def schedules(token: str) -> dict[str, list[str | None]]:
        run_id = api.add_run(token, seed=42, **rates)

        async def go(gateway: str) -> None:
            # Together, so the two agents' calls interleave.
            await asyncio.gather(
                call_times(f"{gateway}/mcp/{token}/agent-a", calls),
                call_times(f"{gateway}/mcp/{token}/agent-b", calls),
            )

        with running_gateway() as gateway:
            asyncio.run(go(gateway))
        result: dict[str, list[str | None]] = {"agent-a": [], "agent-b": []}
        for span in api.spans(run_id, 2 * calls):
            fault = span["fault"]
            result[span["agent_name"]].append(fault["type"] if fault else None)
        return result

    first = schedules("first")
    assert schedules("second") == first
    assert first["agent-a"] != first["agent-b"]


def test_listing_tools_uses_no_draw(gateway, api):
    rates = {"seed": 7, "error_rate": 0.5}
    plain, listing = api.add_run("plain", **rates), api.add_run("listing", **rates)

    async def go():
        await call_times(f"{gateway}/mcp/plain/agent-a", 8)
        async with Client(f"{gateway}/mcp/listing/agent-a") as agent:
            for _ in range(8):
                await agent.list_tools(cache_mode="bypass")
                await agent.call_tool(*READ_FILE)

    asyncio.run(go())
    faults = [span["fault"] for span in api.spans(plain, 8)]
    assert [span["fault"] for span in api.spans(listing, 8)] == faults
    assert None in faults and {"type": "error"} in faults


def test_logs_never_contain_a_run_token(api, capsys):
    api.add_run(TOKEN)
    api.spans_status = 500
    with running_gateway() as gateway:
        asyncio.run(call_times(f"{gateway}/mcp/{TOKEN}/agent-a", 1))
        unknown = TOKEN[::-1]
        for path in (
            f"/mcp/{unknown}/agent-a",
            f"/mcp/{TOKEN}",
            f"/mcp//{TOKEN}/agent-a",
            f"/{TOKEN}/agent-a",
            f"/.well-known/oauth-protected-resource/mcp/{TOKEN}/agent-a",
            f"/mcp/{TOKEN}/bad%20name",
            f"/other?token={TOKEN}",
        ):
            assert httpx2.get(gateway + path).status_code == 404
        api.connect_status = 500
        assert post_initialize(f"{gateway}/mcp/{unknown}/agent-a").status_code == 503
        time.sleep(1.5)  # let the span batch fail
    output = "".join(capsys.readouterr())
    assert f"/mcp/{TOKEN[:4]}.../agent-a" in output
    assert "Dropped 1 spans" in output
    assert "answered a run connection with 500" in output
    assert TOKEN not in output
    assert unknown not in output


CONNECT_ANSWER = {
    "id": "0199f3a0-0000-7000-8000-000000000001",
    "seed": 3,
    "config": {"faults": {"error_rate": 0.5}},
    "expires_at": "2027-01-02T03:04:05Z",
    "next_sequence": 5,
    "report_schema": {"type": "object"},
}


class TestConnectAnswer:
    def connect(self, answer: dict) -> Run:
        async def go() -> Run:
            transport = httpx2.MockTransport(lambda request: httpx2.Response(200, json=answer))
            async with httpx2.AsyncClient(base_url="http://api", transport=transport) as api:
                return await RunRegistry(api).connect("token", "agent-a")

        return asyncio.run(go())

    def test_is_parsed(self):
        run = self.connect(CONNECT_ANSWER)
        assert run.id == UUID(CONNECT_ANSWER["id"])
        assert run.expires_at == datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC)
        assert run.report_schema == {"type": "object"}
        assert run.tool_calls == 5
        assert [run.next_sequence(), run.next_sequence()] == [5, 6]
        assert run.tool_calls == 7

    @pytest.mark.parametrize("field", ["expires_at", "next_sequence", "report_schema"])
    def test_missing_field_is_unusable(self, field):
        answer = {name: value for name, value in CONNECT_ANSWER.items() if name != field}
        with pytest.raises(ApiUnavailableError):
            self.connect(answer)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("expires_at", None),
            ("expires_at", "soon"),
            ("expires_at", "2027-01-02T03:04:05"),  # no timezone
            ("next_sequence", None),
            ("report_schema", None),
            ("report_schema", ["type"]),
        ],
    )
    def test_invalid_field_is_unusable(self, field, value):
        with pytest.raises(ApiUnavailableError):
            self.connect({**CONNECT_ANSWER, field: value})
