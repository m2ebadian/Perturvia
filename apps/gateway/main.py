"""Streamable HTTP gateway between agents and the repo tools.

It forwards agents' MCP calls, applies their run's faults, and records each tool
call as a span.
"""

import math
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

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
)
from perturvia.faults import run_with_fault
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from log_masking import log_config
from runs import ApiUnavailableError, Run, RunRegistry, UnknownRunError
from spans import SpanSender
from upstream import Upstream, UpstreamRegistry, UpstreamUnavailableError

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


def create_mcp_server(runs: RunRegistry, upstreams: UpstreamRegistry, spans: SpanSender) -> Server:
    """Create the MCP server whose tools are the upstream's tools.

    The run token is read from each request's URL, not stored in the session,
    so a session can never be used to reach another run.
    """

    async def list_tools(
        ctx: ServerRequestContext, params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        upstream = upstreams.get(ctx.request.path_params["run_token"])
        try:
            return await upstream.list_tools(cursor=params.cursor if params else None)
        except UpstreamUnavailableError as exc:
            # MCP has no tool error for listing, so this is a protocol error.
            raise MCPError(INTERNAL_ERROR, str(exc)) from exc

    async def call_tool(ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        run_token = ctx.request.path_params["run_token"]
        return await call_with_faults(
            runs.get(run_token),
            ctx.request.path_params["agent_name"],
            upstreams.get(run_token),
            spans,
            params,
        )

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
            # layer rejects (such as a malformed body) don't start one.
            if message["type"] == "http.response.start" and message["status"] < 400:
                self._upstreams.get(path_params["run_token"])
            await send(message)

        await self._sessions.handle_request(scope, receive, start_upstream_then_send)


def create_app() -> Starlette:
    """Create the gateway's web app."""
    api = httpx2.AsyncClient(base_url=load_api_url(), timeout=API_TIMEOUT_S)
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
        async with api, spans.run(), upstreams.run(), sessions.run():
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
