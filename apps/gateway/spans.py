"""Turn tool calls into spans and send them to the API in the background."""

import json
import logging
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import anyio
import httpx2
from perturvia.faults import FaultPolicy, FaultType

logger = logging.getLogger(__name__)

MAX_RESPONSE_CHARS = 20_000
MAX_NAME_CHARS = 255  # the API's limit

MAX_QUEUED_SPANS = 2_000
MAX_SPANS_PER_REQUEST = 100
# How long a span waits for others to share its request.
BATCH_WAIT_S = 1.0
FLUSH_TIMEOUT_S = 3.0
# How long a report waits for the spans of earlier tool calls.
REPORT_WAIT_S = 5.0


def _storable(text: str) -> str:
    """Replace characters PostgreSQL can't store: NUL and lone surrogates."""
    return text.encode("utf-8", "replace").decode("utf-8").replace("\x00", "\ufffd")


def _fault_record(fault: FaultType, policy: FaultPolicy) -> dict[str, Any]:
    """The fault type plus the delay it used, as the SDK records it."""
    record: dict[str, Any] = {"type": fault}
    if fault == "latency":
        record["latency_ms"] = policy.latency_ms
    elif fault == "timeout":
        record["timeout_ms"] = policy.timeout_ms
    return record


def build_span(
    *,
    sequence: int,
    tool_name: str,
    agent_name: str,
    arguments: dict[str, Any] | None,
    response: str,
    error_type: str | None,
    fault: FaultType | None,
    policy: FaultPolicy,
    started_at: datetime,
    duration_ms: float,
) -> dict[str, Any]:
    """Build one tool span in the shape the API and the evaluator expect."""
    attributes: dict[str, Any] = {
        "tool.arguments": json.dumps(arguments or {}, default=str),
        "tool.response": _storable(response[:MAX_RESPONSE_CHARS]),
    }
    if len(response) > MAX_RESPONSE_CHARS:
        attributes["tool.response_truncated"] = True

    fault_record = None
    if fault in ("malformed", "injection") and error_type is not None:
        # These only change a successful result, so nothing was applied here.
        attributes["perturvia.fault_drawn"] = fault
    elif fault is not None:
        fault_record = _fault_record(fault, policy)

    return {
        "id": str(uuid4()),
        "sequence": sequence,
        "kind": "tool",
        # One invalid name would make the API reject the whole batch.
        "name": _storable(tool_name).strip()[:MAX_NAME_CHARS].strip() or "unknown",
        "agent_name": agent_name,
        "status": "ok" if error_type is None else "error",
        "error_type": error_type,
        "started_at": started_at.isoformat(),
        "duration_ms": duration_ms,
        "attributes": attributes,
        "fault": fault_record,
    }


class SpanSender:
    """Sends spans in batches from a background task.

    Failures are logged and the spans dropped. They never reach a tool call.
    """

    def __init__(self, api: httpx2.AsyncClient) -> None:
        self._api = api
        self._queue: deque[tuple[UUID, dict[str, Any]]] = deque()
        self._in_flight = 0
        self._overflowed = 0
        self._wake = anyio.Event()
        self._all_sent = anyio.Event()  # replaced each time the queue is emptied
        self._stopping = anyio.Event()

    def record(self, run_id: UUID, **call: Any) -> None:
        """Queue the span of one tool call. Takes the arguments of build_span.

        Never raises, because this runs inside the agent's tool call.
        """
        try:
            self.add(run_id, build_span(**call))
        except Exception as exc:
            logger.warning("Dropped 1 span of run %s: could not build it: %r", run_id, exc)

    def add(self, run_id: UUID, span: dict[str, Any]) -> None:
        """Queue a span without waiting. If the queue is full, drop it."""
        if len(self._queue) >= MAX_QUEUED_SPANS:
            self._overflowed += 1
        else:
            self._queue.append((run_id, span))
        self._wake.set()

    async def wait_until_sent(self) -> None:
        """Wait until no span is queued or being sent, for at most REPORT_WAIT_S."""
        with anyio.move_on_after(REPORT_WAIT_S):
            while self._queue or self._in_flight:
                await self._all_sent.wait()
            return
        logger.warning("Submitting a report before all spans were sent")

    @asynccontextmanager
    async def run(self) -> AsyncIterator[None]:
        """Send spans in the background; on exit, flush for a limited time."""
        async with anyio.create_task_group() as task_group:
            task_group.start_soon(self._send_until_stopped)
            try:
                yield
            finally:
                self._stopping.set()
                self._wake.set()
                task_group.cancel_scope.deadline = anyio.current_time() + FLUSH_TIMEOUT_S
        self._log_overflow()
        unsent = len(self._queue) + self._in_flight
        if unsent:
            logger.warning("Dropped %d spans that were not sent before shutdown", unsent)

    async def _send_until_stopped(self) -> None:
        while self._queue or not self._stopping.is_set():
            await self._wake.wait()
            with anyio.move_on_after(BATCH_WAIT_S):
                await self._stopping.wait()
            self._wake = anyio.Event()
            while self._queue:
                await self._send_batch()
            self._all_sent.set()
            self._all_sent = anyio.Event()
            self._log_overflow()

    async def _send_batch(self) -> None:
        spans_by_run: defaultdict[UUID, list[dict[str, Any]]] = defaultdict(list)
        for _ in range(min(len(self._queue), MAX_SPANS_PER_REQUEST)):
            run_id, span = self._queue.popleft()
            spans_by_run[run_id].append(span)
            self._in_flight += 1
        for run_id, spans in spans_by_run.items():
            await self._post(run_id, spans)
            self._in_flight -= len(spans)

    async def _post(self, run_id: UUID, spans: list[dict[str, Any]]) -> None:
        try:
            response = await self._api.post(f"/v1/traces/{run_id}/spans", json={"spans": spans})
            problem = None if response.is_success else f"HTTP {response.status_code}"
        except Exception as exc:
            # Any error: raising here would stop the gateway.
            problem = repr(exc)
        if problem is not None:
            logger.warning("Dropped %d spans of run %s: %s", len(spans), run_id, problem)

    def _log_overflow(self) -> None:
        if self._overflowed:
            logger.warning("Dropped %d spans because the queue was full", self._overflowed)
            self._overflowed = 0
