"""Streamable HTTP gateway between agents and the repo tools.

It forwards agents' MCP calls, applies their run's faults, and records each tool
call as a span.
"""

import json
import logging
import math
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import anyio
import httpx2
import uvicorn
from mcp.server import Server, ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from mcp.shared.exceptions import MCPError
from mcp_types import (
    INTERNAL_ERROR,
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
)
from perturvia.faults import run_with_fault
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from log_masking import log_config
from runs import ApiUnavailableError, ReportConflictError, Run, RunRegistry, UnknownRunError
from spans import SpanSender
from upstream import Upstream, UpstreamRegistry, UpstreamUnavailableError

logger = logging.getLogger(__name__)

HOST_ENV_VAR = "PERTURVIA_GATEWAY_HOST"
HOST = "127.0.0.1"
PORT = 8100
# Agents keep a stream open, so without a limit shutdown would wait for them.
SHUTDOWN_TIMEOUT_S = 3

CALL_TIMEOUT_ENV_VAR = "PERTURVIA_GATEWAY_CALL_TIMEOUT_S"
DEFAULT_CALL_TIMEOUT_S = 30.0

API_URL_ENV_VAR = "PERTURVIA_API_URL"
DEFAULT_API_URL = "http://localhost:8000"
API_TIMEOUT_S = 5.0

API_KEY_ENV_VAR = "PERTURVIA_GATEWAY_KEY"
API_KEY = re.compile(r"pvk_[A-Za-z0-9_-]+")

# How often to ask the API whether the connected runs are still going.
RUN_CHECK_INTERVAL_S = 60
ACTIVE_STATUSES = ("pending", "running")

SUBMIT_REPORT = "submit_report"
SUBMIT_REPORT_DESCRIPTION = "Submit your final report. An accepted report ends the run."
RUN_ENDED_MESSAGE = "This run has ended."

AGENT_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")

# Only accept requests addressed to this machine, so a website open in the
# browser cannot reach the gateway through DNS rebinding.
LOCALHOST_ONLY = TransportSecuritySettings(
    allowed_hosts=["127.0.0.1:*", "localhost:*"],
    allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
)


def load_host() -> str:
    """Return the address to listen on, localhost unless configured."""
    return os.getenv(HOST_ENV_VAR, "").strip() or HOST


def load_api_url() -> str:
    """Return the Perturvia API's base URL."""
    return os.getenv(API_URL_ENV_VAR, "").strip() or DEFAULT_API_URL


def load_api_key() -> str:
    """Return the service key the gateway sends to the API.

    Raises:
        RuntimeError: If the environment variable is not set to a well-formed key.
    """
    api_key = os.getenv(API_KEY_ENV_VAR, "").strip()
    # The whole key is checked, because httpx2 can repeat a header it rejects in its
    # error message, which would put the key in the logs.
    if not API_KEY.fullmatch(api_key):
        # Not the value: a mistyped key is still a secret.
        raise RuntimeError(f"{API_KEY_ENV_VAR} must be a service key that starts with pvk_")
    return api_key


def load_call_timeout() -> float:
    """Return the configured call timeout in seconds.

    Raises:
        RuntimeError: If the environment variable is not a positive number.
    """
    raw_timeout = os.getenv(CALL_TIMEOUT_ENV_VAR, "").strip()
    if not raw_timeout:
        return DEFAULT_CALL_TIMEOUT_S
    try:
        timeout = float(raw_timeout)
    except ValueError:
        timeout = math.nan
    if not (math.isfinite(timeout) and timeout > 0):
        raise RuntimeError(f"{CALL_TIMEOUT_ENV_VAR} must be a positive number: {raw_timeout!r}")
    return timeout


def _text_result(text: str, *, is_error: bool) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=is_error)


def _result_text(result: CallToolResult) -> str:
    return "\n".join(block.text for block in result.content if block.type == "text")


async def call_with_faults(
    run: Run,
    agent_name: str,
    upstream: Upstream,
    spans: SpanSender,
    params: CallToolRequestParams,
) -> CallToolResult:
    """Make one tool call, applying the run's faults, and queue its span."""
    # No await before the draw, so sequence and faults follow the order of arrival.
    sequence = run.next_sequence()
    fault = run.policy.decide(run.rng(agent_name))
    started_at = datetime.now(UTC)
    start = time.perf_counter()

    real_result: CallToolResult | None = None
    response = ""
    error_type: str | None = None

    async def call_real() -> tuple[str, bool]:
        nonlocal real_result, error_type
        try:
            real_result = await upstream.call_tool(params.name, params.arguments)
            if real_result.is_error:
                error_type = "tool_error"
        except UpstreamUnavailableError as exc:
            real_result = _text_result(str(exc), is_error=True)
            error_type = exc.error_type
        return _result_text(real_result), not real_result.is_error

    try:
        result = await run_with_fault(fault, run.policy, call_real)
        response = result.text
        if result.injected_error is not None:
            error_type = result.injected_error
        if real_result is not None and result.text == _result_text(real_result):
            return real_result  # unchanged, so pass on the original
        return _text_result(result.text, is_error=not result.ok)
    except MCPError as exc:
        # The process answered with a protocol error, which the agent gets as one.
        response = str(exc)
        error_type = "tool_error"
        raise
    except anyio.get_cancelled_exc_class():
        error_type = "cancelled"  # the agent disconnected or gave up
        raise
    finally:
        spans.record(
            run.id,
            sequence=sequence,
            tool_name=params.name,
            agent_name=agent_name,
            arguments=params.arguments,
            response=response,
            error_type=error_type,
            fault=fault,
            policy=run.policy,
            started_at=started_at,
            duration_ms=(time.perf_counter() - start) * 1000,
        )


def with_submit_report(result: ListToolsResult, run: Run) -> ListToolsResult:
    """Add the gateway's submit_report to the last page of the upstream's tools."""
    tools = [tool for tool in result.tools if tool.name != SUBMIT_REPORT]
    if len(tools) < len(result.tools):
        logger.warning("Replaced the upstream's own %s tool", SUBMIT_REPORT)
    if result.next_cursor is None:
        tools.append(
            Tool(
                name=SUBMIT_REPORT,
                description=SUBMIT_REPORT_DESCRIPTION,
                input_schema=run.report_schema,
            )
        )
    return result.model_copy(update={"tools": tools})


def end_run(runs: RunRegistry, upstreams: UpstreamRegistry, run_token: str) -> None:
    """Forget a run that has ended and stop its repo-tools process."""
    run = runs.forget(run_token)
    upstreams.stop(run_token)
    if run is not None:
        logger.info("Run %s ended", run.id)


async def check_run(runs: RunRegistry, upstreams: UpstreamRegistry, run_token: str) -> None:
    """End the run if the API says it is over. Without a clear answer, keep it."""
    try:
        run = runs.get(run_token)
    except UnknownRunError:
        return  # it ended while other runs were being checked

    try:
        is_active = await runs.request_status(run_token) in ACTIVE_STATUSES
    except UnknownRunError:
        is_active = False
    except ApiUnavailableError:
        return  # already logged
    except Exception:
        # Any error: raising here would stop the gateway.
        logger.exception("Could not check run %s", run.id)
        return
    if not is_active:
        end_run(runs, upstreams, run_token)


async def check_runs(runs: RunRegistry, upstreams: UpstreamRegistry) -> None:
    """Keep checking the connected runs, because the API can end a run by itself."""
    while True:
        await anyio.sleep(RUN_CHECK_INTERVAL_S)
        for run_token in runs.tokens():
            await check_run(runs, upstreams, run_token)


@asynccontextmanager
async def run_checker(runs: RunRegistry, upstreams: UpstreamRegistry) -> AsyncIterator[None]:
    """Check the runs in the background until exit."""
    async with anyio.create_task_group() as task_group:
        task_group.start_soon(check_runs, runs, upstreams)
        try:
            yield
        finally:
            task_group.cancel_scope.cancel()


async def submit_report(
    runs: RunRegistry,
    upstreams: UpstreamRegistry,
    run: Run,
    spans: SpanSender,
    run_token: str,
    agent_name: str,
    report: dict[str, Any],
) -> CallToolResult:
    """Send the agent's report to the API and tell the agent what came of it.

    This is not one of the run's tool calls: it uses no sequence number and no
    random draw, and records no span, so it can't change the run's faults.
    """
    try:
        json.dumps(report, allow_nan=False)
    except ValueError:
        return _text_result(
            "The report was not submitted: it contains a number JSON can't represent, "
            f"such as Infinity or NaN. Fix the report and call {SUBMIT_REPORT} again. "
            "This did not use up an attempt.",
            is_error=True,
        )

    # The API scores the run when it accepts the report, so it needs the spans first.
    await spans.wait_until_sent()
    try:
        result = await runs.submit_report(run_token, agent_name, report, run.tool_calls)
    except UnknownRunError:
        end_run(runs, upstreams, run_token)
        return _text_result(RUN_ENDED_MESSAGE, is_error=True)
    except ReportConflictError as exc:
        end_run(runs, upstreams, run_token)
        return _text_result(str(exc), is_error=True)
    except ApiUnavailableError:
        return _text_result(
            "Could not reach Perturvia to submit the report. Try again.", is_error=True
        )

    if result.accepted:
        end_run(runs, upstreams, run_token)
        return _text_result("Report accepted. The run is over.", is_error=False)

    if result.attempts_left > 0:
        next_step = (
            f"Fix the report and call {SUBMIT_REPORT} again. Attempts left: {result.attempts_left}."
        )
    else:
        end_run(runs, upstreams, run_token)
        next_step = "No attempts are left. The run has ended as failed."
    errors = "\n".join(f"- {error}" for error in result.errors)
    return _text_result(f"The report is not valid:\n{errors}\n{next_step}", is_error=True)


def create_mcp_server(runs: RunRegistry, upstreams: UpstreamRegistry, spans: SpanSender) -> Server:
    """Create the MCP server whose tools are the upstream's tools plus submit_report.

    The run token is read from each request's URL, not stored in the session,
    so a session can never be used to reach another run.
    """

    async def list_tools(
        ctx: ServerRequestContext, params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        run_token = ctx.request.path_params["run_token"]
        try:
            run = runs.get(run_token)
        except UnknownRunError as exc:
            raise MCPError(INTERNAL_ERROR, RUN_ENDED_MESSAGE) from exc
        upstream = upstreams.get(run_token)
        try:
            result = await upstream.list_tools(cursor=params.cursor if params else None)
        except UpstreamUnavailableError as exc:
            # MCP has no tool error for listing, so this is a protocol error.
            raise MCPError(INTERNAL_ERROR, str(exc)) from exc
        return with_submit_report(result, run)

    async def call_tool(ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        run_token = ctx.request.path_params["run_token"]
        agent_name = ctx.request.path_params["agent_name"]
        try:
            run = runs.get(run_token)
        except UnknownRunError:
            return _text_result(RUN_ENDED_MESSAGE, is_error=True)
        if run.has_expired():
            end_run(runs, upstreams, run_token)
            return _text_result(RUN_ENDED_MESSAGE, is_error=True)

        if params.name == SUBMIT_REPORT:
            report = params.arguments or {}
            return await submit_report(runs, upstreams, run, spans, run_token, agent_name, report)
        return await call_with_faults(run, agent_name, upstreams.get(run_token), spans, params)

    return Server("perturvia-gateway", on_list_tools=list_tools, on_call_tool=call_tool)


class AgentEndpoint:
    """ASGI endpoint for one agent's connection to a run.

    A class rather than a function because Starlette then passes on every HTTP
    method and the raw ASGI arguments, which the MCP session manager needs.
    """

    def __init__(
        self,
        runs: RunRegistry,
        upstreams: UpstreamRegistry,
        sessions: StreamableHTTPSessionManager,
    ) -> None:
        self._runs = runs
        self._upstreams = upstreams
        self._sessions = sessions
        self._security = TransportSecurityMiddleware(LOCALHOST_ONLY)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path_params = scope["path_params"]
        if not AGENT_NAME.fullmatch(path_params["agent_name"]):
            await PlainTextResponse("Invalid agent name", status_code=404)(scope, receive, send)
            return

        # The MCP layer checks this too, but connecting already marks the run as
        # started, and another website must not be able to do that.
        rejection = await self._security.validate_request(Request(scope))
        if rejection is not None:
            await rejection(scope, receive, send)
            return

        # Clients close their session after the run has ended. It is no use to anyone by
        # then, and asking the API would only turn this into a 404.
        if scope["method"] == "DELETE" and not self._runs.is_connected(path_params["run_token"]):
            await Response(status_code=204)(scope, receive, send)
            return

        try:
            await self._runs.connect(path_params["run_token"], path_params["agent_name"])
        except UnknownRunError:
            await PlainTextResponse("Run not found", status_code=404)(scope, receive, send)
            return
        except ApiUnavailableError:
            response = PlainTextResponse("The Perturvia API is unavailable", status_code=503)
            await response(scope, receive, send)
            return

        async def start_upstream_then_send(message: Message) -> None:
            # Start the process once a request is accepted, so requests the MCP
            # layer rejects (such as a malformed body) don't start one. The request
            # may have ended the run, which must not start a new process either.
            accepted = message["type"] == "http.response.start" and message["status"] < 400
            if accepted and self._runs.is_connected(path_params["run_token"]):
                self._upstreams.get(path_params["run_token"])
            await send(message)

        await self._sessions.handle_request(scope, receive, start_upstream_then_send)


def create_app() -> Starlette:
    """Create the gateway's web app."""
    api = httpx2.AsyncClient(
        base_url=load_api_url(),
        headers={"Authorization": f"Bearer {load_api_key()}"},
        timeout=API_TIMEOUT_S,
    )
    runs = RunRegistry(api)
    spans = SpanSender(api)
    upstreams = UpstreamRegistry(load_call_timeout())
    sessions = StreamableHTTPSessionManager(
        create_mcp_server(runs, upstreams, spans), security_settings=LOCALHOST_ONLY
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        # Closed in reverse order: sessions first, so no agent is still calling a
        # stopped upstream, and spans after both, so the last calls are flushed.
        async with (
            api,
            spans.run(),
            upstreams.run(),
            run_checker(runs, upstreams),
            sessions.run(),
        ):
            yield

    route = Route("/mcp/{run_token}/{agent_name}", AgentEndpoint(runs, upstreams, sessions))
    return Starlette(routes=[route], lifespan=lifespan)


if __name__ == "__main__":
    uvicorn.run(
        create_app(),
        host=load_host(),
        port=PORT,
        log_config=log_config(),
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT_S,
    )
