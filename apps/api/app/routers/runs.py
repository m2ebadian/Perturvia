import logging
import os
import secrets
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.benchmarks import load_benchmarks
from app.database.dependencies import get_db
from app.models.trace import Trace
from app.run_tokens import generate_token, hash_token, mask_token
from app.schemas.run import RunConnect, RunConnected, RunCreate, RunCreated
from app.strict_json import StrictJSONRoute

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/runs", tags=["runs"], route_class=StrictJSONRoute)

GATEWAY_URL_ENV_VAR = "PERTURVIA_GATEWAY_PUBLIC_URL"
DEFAULT_GATEWAY_URL = "http://localhost:8100"

TOKEN_LIFETIME = timedelta(hours=24)

# Loaded at import so an image built without the benchmarks fails at startup.
BENCHMARKS = load_benchmarks()


def _gateway_url(token: str) -> str:
    """Return a run's gateway URL. The agent appends its name."""
    base_url = os.getenv(GATEWAY_URL_ENV_VAR, "").strip() or DEFAULT_GATEWAY_URL
    return f"{base_url.rstrip('/')}/mcp/{token}/"


@router.post("", response_model=RunCreated, status_code=201)
def create_run(run: RunCreate, db: Annotated[Session, Depends(get_db)]):
    benchmark = BENCHMARKS.get(run.benchmark)
    if benchmark is None:
        raise HTTPException(status_code=422, detail="Unknown benchmark")

    token = generate_token()
    now = datetime.now(UTC)
    trace = Trace(
        task=benchmark.task,
        status="pending",
        seed=secrets.randbelow(2**53) if run.seed is None else run.seed,
        # Every fault setting is stored, so new SDK defaults never change old runs.
        config={"benchmark": benchmark.id, "faults": asdict(run.faults)},
        created_at=now,
        token_hash=hash_token(token),
        token_expires_at=now + TOKEN_LIFETIME,
    )
    db.add(trace)
    db.commit()
    db.refresh(trace)

    return RunCreated(
        id=trace.id,
        status=trace.status,
        seed=trace.seed,
        expires_at=trace.token_expires_at,
        gateway_url=_gateway_url(token),
    )


def _rejection_reason(trace: Trace | None, now: datetime) -> str | None:
    """Return why an agent can't connect to this run, or None if it can."""
    if trace is None:
        return "unknown token"
    if trace.status not in ("pending", "running"):
        return f"run is {trace.status}"
    if trace.token_expires_at is None or trace.token_expires_at <= now:
        return "token expired"
    return None


@router.post("/connect", response_model=RunConnected)
def connect_run(body: RunConnect, db: Annotated[Session, Depends(get_db)]):
    # Locked so that two agents connecting at once can't both set started_at.
    trace = db.scalar(
        select(Trace).where(Trace.token_hash == hash_token(body.token)).with_for_update()
    )
    now = datetime.now(UTC)
    reason = _rejection_reason(trace, now)
    if reason is not None:
        logger.warning("Refused run connection, token %s: %s", mask_token(body.token), reason)
        # The same answer every time, so callers can't probe which tokens exist.
        raise HTTPException(status_code=404, detail="Run not found")

    if trace.status == "pending":
        trace.status = "running"
        trace.started_at = now
    db.commit()

    return RunConnected(id=trace.id, status=trace.status, seed=trace.seed, config=trace.config)
