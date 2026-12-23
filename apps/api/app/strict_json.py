import json
import math
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute


def _reject_constant(name: str) -> None:
    raise json.JSONDecodeError(f"{name} is not a valid JSON number", name, 0)


def _parse_float(text: str) -> float:
    value = float(text)
    # A valid literal such as 1e999 still overflows to infinity.
    if not math.isfinite(value):
        raise json.JSONDecodeError(f"{text} is out of range", text, 0)
    return value


class StrictJSONRequest(Request):
    """Request that rejects NaN and infinity, which Python's parser accepts."""

    async def json(self) -> Any:
        if not hasattr(self, "_json"):
            self._json = json.loads(
                await self.body(), parse_constant=_reject_constant, parse_float=_parse_float
            )
        return self._json


class StrictJSONRoute(APIRoute):
    """Route whose body is parsed strictly.

    FastAPI turns the parser's JSONDecodeError into a 422. Rejecting these
    values later doesn't work: the 422 body would echo them and fail to
    serialize, which gives the client a 500.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def strict_handler(request: Request) -> Response:
            return await handler(StrictJSONRequest(request.scope, request.receive))

        return strict_handler
