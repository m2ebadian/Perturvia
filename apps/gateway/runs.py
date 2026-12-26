"""The runs agents are connected to, looked up through the API."""

import logging
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import anyio
import httpx2
from perturvia.faults import FaultPolicy, derive_seed

logger = logging.getLogger(__name__)


class UnknownRunError(Exception):
    """The API does not accept this run token."""


class ApiUnavailableError(Exception):
    """The API could not be reached or gave no usable answer."""


class ReportConflictError(Exception):
    """The run already has a different report. The message is safe to show to agents."""


@dataclass(frozen=True)
class ReportResult:
    """The API's verdict on a submitted report."""

    accepted: bool
    errors: list[str]
    attempts_left: int


@dataclass
class Run:
    """One run, with the state its agents' tool calls share."""

    id: UUID
    seed: int
    policy: FaultPolicy
    expires_at: datetime
    report_schema: dict[str, Any]
    _next_sequence: int = 0
    _rngs: dict[str, random.Random] = field(default_factory=dict)

    def next_sequence(self) -> int:
        """Return the number of the next tool call in this run and move on by one."""
        sequence = self._next_sequence
        self._next_sequence += 1
        return sequence

    @property
    def tool_calls(self) -> int:
        """How many sequence numbers were used, including before a gateway restart."""
        return self._next_sequence

    def has_expired(self) -> bool:
        """Return whether the run's token has expired."""
        return datetime.now(UTC) >= self.expires_at

    def rng(self, agent_name: str) -> random.Random:
        """Return the agent's random generator, the same one for the whole run."""
        if agent_name not in self._rngs:
            self._rngs[agent_name] = random.Random(derive_seed(self.seed, agent_name))
        return self._rngs[agent_name]


def _parse_run(body: dict[str, Any]) -> Run:
    """Build a run from the API's answer to a connection.

    Raises:
        KeyError, TypeError, ValueError: If a field is missing or not usable.
    """
    expires_at = datetime.fromisoformat(body["expires_at"])
    if expires_at.tzinfo is None:
        raise ValueError("expires_at has no timezone")
    report_schema = body["report_schema"]
    if not isinstance(report_schema, dict):
        raise TypeError("report_schema is not an object")
    return Run(
        id=UUID(str(body["id"])),
        seed=int(body["seed"]),
        # No default policy: a run without its faults would give misleading results.
        policy=FaultPolicy(**body["config"]["faults"]),
        expires_at=expires_at,
        report_schema=report_schema,
        _next_sequence=int(body["next_sequence"]),
    )


class RunRegistry:
    """Connects run tokens to runs, asking the API once per token."""

    def __init__(self, api: httpx2.AsyncClient) -> None:
        self._api = api
        self._runs: dict[str, Run] = {}
        self._locks: dict[str, anyio.Lock] = {}

    def get(self, run_token: str) -> Run:
        """Return a run that is already connected.

        Raises:
            UnknownRunError: If the run was forgotten after its request was let in.
        """
        try:
            return self._runs[run_token]
        except KeyError:
            raise UnknownRunError from None  # the KeyError would show the token

    def tokens(self) -> list[str]:
        """Return the tokens of all connected runs, as a copy that is safe to iterate over."""
        return list(self._runs)

    def is_connected(self, run_token: str) -> bool:
        """Return whether the run is connected and has not been forgotten."""
        return run_token in self._runs

    def forget(self, run_token: str) -> Run | None:
        """Drop a run that has ended, so the next request asks the API again.

        Returns the run, or None if it was already forgotten.
        """
        return self._runs.pop(run_token, None)

    async def connect(self, run_token: str, agent_name: str) -> Run:
        """Return the token's run, asking the API the first time.

        Failures are not cached, so an agent can try again.

        Raises:
            UnknownRunError: If the API does not accept the token.
            ApiUnavailableError: If the API gave no usable answer.
        """
        if run_token in self._runs:
            return self._runs[run_token]

        # Agents that connect at the same time wait here for a single request.
        lock = self._locks.setdefault(run_token, anyio.Lock())
        try:
            async with lock:
                if run_token not in self._runs:
                    self._runs[run_token] = await self._request_run(run_token, agent_name)
                return self._runs[run_token]
        finally:
            # Unknown tokens must not pile up locks.
            if not lock.locked() and self._locks.get(run_token) is lock:
                del self._locks[run_token]

    async def _request_run(self, run_token: str, agent_name: str) -> Run:
        try:
            response = await self._api.post(
                "/v1/runs/connect", json={"token": run_token, "agent_name": agent_name}
            )
        except httpx2.HTTPError as exc:
            logger.warning("Could not reach the API to connect a run: %r", exc)
            raise ApiUnavailableError from exc

        if response.status_code == 404:
            raise UnknownRunError
        if not response.is_success:
            # Not the body: a validation error repeats the token.
            logger.warning("The API answered a run connection with %s", response.status_code)
            raise ApiUnavailableError

        try:
            return _parse_run(response.json())
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("The API's answer to a run connection is not usable: %r", exc)
            raise ApiUnavailableError from exc

    async def request_status(self, run_token: str) -> str:
        """Ask the API for a connected run's current status.

        Raises:
            UnknownRunError: If the API no longer accepts the token, or the run
                was forgotten.
            ApiUnavailableError: If the API gave no usable answer.
        """
        run = self.get(run_token)
        try:
            response = await self._api.post("/v1/runs/status", json={"token": run_token})
        except Exception as exc:
            # Any error: raising something unexpected would stop the gateway's checks.
            logger.warning("Could not reach the API to check run %s: %r", run.id, exc)
            raise ApiUnavailableError from exc

        if response.status_code == 404:
            raise UnknownRunError
        if not response.is_success:
            # Not the body: a validation error repeats the token.
            logger.warning(
                "The API answered a check of run %s with %s", run.id, response.status_code
            )
            raise ApiUnavailableError

        try:
            status = response.json()["status"]
            if not isinstance(status, str):
                raise TypeError("status is not a string")
            return status
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("The API's answer to a check of run %s is not usable: %r", run.id, exc)
            raise ApiUnavailableError from exc

    async def submit_report(
        self, run_token: str, agent_name: str, report: dict[str, Any], tool_calls: int
    ) -> ReportResult:
        """Send an agent's report to the API and return the verdict.

        Raises:
            UnknownRunError: If the run has ended or its token expired.
            ReportConflictError: If the run already has a different report.
            ApiUnavailableError: If the API gave no usable answer.
        """
        body = {
            "token": run_token,
            "agent_name": agent_name,
            "report": report,
            "tool_calls": tool_calls,
        }
        try:
            response = await self._api.post("/v1/runs/report", json=body)
        except httpx2.HTTPError as exc:
            logger.warning("Could not send a report to the API: %r", exc)
            raise ApiUnavailableError from exc

        if response.status_code == 404:
            raise UnknownRunError
        if response.status_code not in (200, 409):
            # Not the body: a validation error repeats the token.
            logger.warning("The API answered a report with %s", response.status_code)
            raise ApiUnavailableError

        try:
            answer = response.json()
            if response.status_code == 409:
                raise ReportConflictError(str(answer["detail"]))
            return ReportResult(
                accepted=bool(answer["accepted"]),
                errors=[str(error) for error in answer["errors"]],
                attempts_left=int(answer["attempts_left"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("The API's answer to a report is not usable: %r", exc)
            raise ApiUnavailableError from exc
