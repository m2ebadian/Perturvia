"""The repo-tools processes behind the gateway, one per run token."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
from anyio.abc import TaskGroup
from mcp import Client, StdioServerParameters
from mcp.shared.exceptions import MCPError
from mcp_types import CONNECTION_CLOSED, CallToolResult, ListToolsResult

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_SERVER_DIR = REPO_ROOT / "apps" / "mcp-server"
FIXTURE_DIR = REPO_ROOT / "benchmarks" / "repo_analysis" / "fixture"

UNAVAILABLE_MESSAGE = "The tool server for this run is unavailable."
TIMEOUT_MESSAGE = "The tool server for this run took too long to answer."


class UpstreamUnavailableError(Exception):
    """The repo-tools process did not answer. The message is safe to show to agents."""

    error_type = "upstream_unavailable"  # recorded on the call's span


class UpstreamTimeoutError(UpstreamUnavailableError):
    """The repo-tools process took longer than the gateway's call timeout."""

    error_type = "gateway_timeout"


def server_params() -> StdioServerParameters:
    """Parameters for starting the repo tools on the benchmark fixture."""
    return StdioServerParameters(
        command="uv",
        args=["run", "main.py"],
        cwd=MCP_SERVER_DIR,
        env={"PERTURVIA_WORKSPACE_ROOT": str(FIXTURE_DIR)},
    )


class Upstream:
    """One repo-tools process and the MCP client connected to it."""

    def __init__(self, call_timeout: float) -> None:
        self._call_timeout = call_timeout
        self._client: Client | None = None
        self._started = anyio.Event()  # also set when starting failed
        self._running = anyio.CancelScope()

    async def run(self) -> None:
        """Start the process and keep it open until stopped or cancelled.

        The MCP client must be opened and closed by the same task, so this runs
        as a background task. It never raises, because an error here would
        cancel the other runs too.
        """
        with self._running:
            try:
                # No cache: every tools/list goes to the process.
                async with Client(server_params(), cache=None) as client:
                    self._client = client
                    self._started.set()
                    await anyio.sleep_forever()
            except Exception:
                logger.exception("The repo-tools process failed")
            finally:
                self._client = None
                self._started.set()

    def stop(self) -> None:
        """Make run() end the process and exit, even if it is still starting.

        Requests in progress and later ones raise UpstreamUnavailableError.
        """
        self._client = None
        self._started.set()  # requests waiting for the start must not wait any longer
        self._running.cancel()

    async def list_tools(self, cursor: str | None = None) -> ListToolsResult:
        return await self._request(lambda client: client.list_tools(cursor=cursor))

    async def call_tool(self, name: str, arguments: dict[str, Any] | None) -> CallToolResult:
        return await self._request(lambda client: client.call_tool(name, arguments))

    async def _request[T](self, send: Callable[[Client], Awaitable[T]]) -> T:
        """Send one request, waiting for the process to start if needed.

        Raises:
            UpstreamUnavailableError: If the process is down.
            UpstreamTimeoutError: If the process is too slow.
            MCPError: If the process answered with a protocol error.
        """
        try:
            with anyio.fail_after(self._call_timeout):
                await self._started.wait()
                if self._client is None:
                    raise UpstreamUnavailableError(UNAVAILABLE_MESSAGE)
                return await send(self._client)
        except UpstreamUnavailableError:
            raise
        except TimeoutError as exc:
            logger.warning("A repo-tools request took longer than %s s", self._call_timeout)
            raise UpstreamTimeoutError(TIMEOUT_MESSAGE) from exc
        except Exception as exc:
            if isinstance(exc, MCPError) and exc.code != CONNECTION_CLOSED:
                raise  # a real answer from the process, so pass it on
            logger.warning("A repo-tools request failed: %r", exc)
            raise UpstreamUnavailableError(UNAVAILABLE_MESSAGE) from exc


class UpstreamRegistry:
    """Starts one upstream per run token and stops it with its run or at shutdown."""

    def __init__(self, call_timeout: float) -> None:
        self._call_timeout = call_timeout
        self._upstreams: dict[str, Upstream] = {}
        self._task_group: TaskGroup | None = None

    @asynccontextmanager
    async def run(self) -> AsyncIterator[None]:
        """Allow upstreams to start; on exit, stop them and wait until they are gone."""
        async with anyio.create_task_group() as task_group:
            self._task_group = task_group
            try:
                yield
            finally:
                self._task_group = None
                task_group.cancel_scope.cancel()

    def get(self, run_token: str) -> Upstream:
        """Return the token's upstream, starting it on first use.

        There is no await here, so agents connecting at the same time cannot
        start two processes. A crashed upstream stays registered and is not
        restarted, so the failure stays visible for the rest of the run.
        """
        upstream = self._upstreams.get(run_token)
        if upstream is None:
            if self._task_group is None:
                raise RuntimeError("The upstream registry is not running.")
            upstream = Upstream(self._call_timeout)
            self._upstreams[run_token] = upstream
            self._task_group.start_soon(upstream.run)
        return upstream

    def stop(self, run_token: str) -> None:
        """Remove the token's upstream and stop its process, if it has one."""
        upstream = self._upstreams.pop(run_token, None)
        if upstream is not None:
            upstream.stop()
