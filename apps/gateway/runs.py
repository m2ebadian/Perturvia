"""The runs agents are connected to, looked up through the API."""

import logging
import random
from dataclasses import dataclass, field
from uuid import UUID

import anyio
import httpx2
from perturvia.faults import FaultPolicy, derive_seed

logger = logging.getLogger(__name__)


class UnknownRunError(Exception):
    """The API does not accept this run token."""


class ApiUnavailableError(Exception):
    """The API could not say which run a token belongs to."""


@dataclass
class Run:
    """One run, with the state its agents' tool calls share."""

    id: UUID
    seed: int
    policy: FaultPolicy
    _next_sequence: int = 0
    _rngs: dict[str, random.Random] = field(default_factory=dict)

    def next_sequence(self) -> int:
        """Return the number of the next tool call in this run, starting at 0."""
        sequence = self._next_sequence
        self._next_sequence += 1
        return sequence

    def rng(self, agent_name: str) -> random.Random:
        """Return the agent's random generator, the same one for the whole run."""
        if agent_name not in self._rngs:
            self._rngs[agent_name] = random.Random(derive_seed(self.seed, agent_name))
        return self._rngs[agent_name]


class RunRegistry:
    """Connects run tokens to runs, asking the API once per token."""

    def __init__(self, api: httpx2.AsyncClient) -> None:
        self._api = api
        self._runs: dict[str, Run] = {}
        self._locks: dict[str, anyio.Lock] = {}

    def get(self, run_token: str) -> Run:
        """Return a run that is already connected."""
        return self._runs[run_token]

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
            body = response.json()
            # No default policy: a run without its faults would give misleading results.
            return Run(
                id=UUID(str(body["id"])),
                seed=int(body["seed"]),
                policy=FaultPolicy(**body["config"]["faults"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("The API's answer to a run connection is not usable: %r", exc)
            raise ApiUnavailableError from exc
