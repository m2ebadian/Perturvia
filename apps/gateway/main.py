"""Streamable HTTP gateway that forwards agents' MCP calls to the repo tools."""

import math
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from mcp.server import Server, ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError
from mcp_types import (
    INTERNAL_ERROR,
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
)
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from log_masking import log_config
from upstream import UpstreamRegistry, UpstreamUnavailableError

HOST_ENV_VAR = "PERTURVIA_GATEWAY_HOST"
HOST = "127.0.0.1"
PORT = 8100
# Agents keep a stream open, so without a limit shutdown would wait for them.
SHUTDOWN_TIMEOUT_S = 3

CALL_TIMEOUT_ENV_VAR = "PERTURVIA_GATEWAY_CALL_TIMEOUT_S"
DEFAULT_CALL_TIMEOUT_S = 30.0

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


def create_mcp_server(upstreams: UpstreamRegistry) -> Server:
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
        upstream = upstreams.get(ctx.request.path_params["run_token"])
        try:
            return await upstream.call_tool(params.name, params.arguments)
        except UpstreamUnavailableError as exc:
            return CallToolResult(content=[TextContent(type="text", text=str(exc))], is_error=True)

    return Server("perturvia-gateway", on_list_tools=list_tools, on_call_tool=call_tool)


class AgentEndpoint:
    """ASGI endpoint for one agent's connection to a run.

    A class rather than a function because Starlette then passes on every HTTP
    method and the raw ASGI arguments, which the MCP session manager needs.
    """

    def __init__(self, upstreams: UpstreamRegistry, sessions: StreamableHTTPSessionManager) -> None:
        self._upstreams = upstreams
        self._sessions = sessions

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path_params = scope["path_params"]
        if not AGENT_NAME.fullmatch(path_params["agent_name"]):
            await PlainTextResponse("Invalid agent name", status_code=404)(scope, receive, send)
            return

        async def start_upstream_then_send(message: Message) -> None:
            # Start the process once a request is accepted, so requests the MCP
            # layer rejects (such as a foreign Host header) don't start one.
            if message["type"] == "http.response.start" and message["status"] < 400:
                self._upstreams.get(path_params["run_token"])
            await send(message)

        await self._sessions.handle_request(scope, receive, start_upstream_then_send)


def create_app() -> Starlette:
    """Create the gateway's web app."""
    upstreams = UpstreamRegistry(load_call_timeout())
    sessions = StreamableHTTPSessionManager(
        create_mcp_server(upstreams), security_settings=LOCALHOST_ONLY
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        # Sessions close first, so no agent is still calling a stopped upstream.
        async with upstreams.run(), sessions.run():
            yield

    route = Route("/mcp/{run_token}/{agent_name}", AgentEndpoint(upstreams, sessions))
    return Starlette(routes=[route], lifespan=lifespan)


if __name__ == "__main__":
    uvicorn.run(
        create_app(),
        host=load_host(),
        port=PORT,
        log_config=log_config(),
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT_S,
    )
