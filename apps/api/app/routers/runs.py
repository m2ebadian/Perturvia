import logging
import os
import secrets
from dataclasses import asdict
from datetime import timedelta
from typing import Annotated, Any, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from jsonschema import Draft202012Validator, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admins import is_admin
from app.auth import require_service_key, require_user
from app.benchmarks import Benchmark, load_benchmarks
from app.database.dependencies import get_db
from app.models.trace import Span, Trace
from app.models.user import User
from app.run_tokens import generate_token, hash_token, mask_token
from app.schemas.run import (
    ReportResult,
    RunConnect,
    RunConnected,
    RunCreate,
    RunCreated,
    RunReport,
    RunStatus,
    RunStatusCheck,
    RunUpdate,
)
from app.schemas.trace import TraceRead
from app.scoring import score_run
from app.strict_json import StrictJSONRoute
from app.visibility import with_ownership

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/runs", tags=["runs"], route_class=StrictJSONRoute)

GATEWAY_URL_ENV_VAR = "PERTURVIA_GATEWAY_PUBLIC_URL"
DEFAULT_GATEWAY_URL = "http://localhost:8100"

TOKEN_LIFETIME = timedelta(hours=24)

MAX_INVALID_REPORTS = 5
MAX_REPORT_ERRORS = 10
MAX_ERROR_LENGTH = 200

# Loaded at import so an image built without the benchmarks fails at startup.
BENCHMARKS = load_benchmarks()


def _gateway_url(token: str) -> str:
    """Return a run's gateway URL. The agent appends its name."""
    base_url = os.getenv(GATEWAY_URL_ENV_VAR, "").strip() or DEFAULT_GATEWAY_URL
    return f"{base_url.rstrip('/')}/mcp/{token}/"


@router.post("", response_model=RunCreated, status_code=201)
def create_run(
    run: RunCreate,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
):
    benchmark = BENCHMARKS.get(run.benchmark)
    if benchmark is None:
        raise HTTPException(status_code=422, detail="Unknown benchmark")

    token = generate_token()
    trace = Trace(
        user_id=user.id,
        task=benchmark.task,
        status="pending",
        seed=secrets.randbelow(2**53) if run.seed is None else run.seed,
        # Every fault setting is stored, so new SDK defaults never change old runs.
        config={"benchmark": benchmark.id, "faults": asdict(run.faults)},
        token_hash=hash_token(token),
        token_expires_at=func.now() + TOKEN_LIFETIME,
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


# Only through the website, so a leaked personal key can't publish private runs.
@router.patch("/{run_id}", response_model=TraceRead, dependencies=[Depends(require_service_key)])
def update_run(
    run_id: UUID,
    body: RunUpdate,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
):
    trace = db.scalar(select(Trace).where(Trace.id == run_id, Trace.user_id == user.id))
    if trace is None:
        # The same answer for someone else's run, so its existence isn't revealed.
        raise HTTPException(status_code=404, detail="Run not found")
    if not is_admin(user):
        raise HTTPException(status_code=403, detail="Only admins can change a run's visibility")

    trace.is_public = body.is_public
    db.commit()
    db.refresh(trace)

    return with_ownership(trace, user)


def _refuse(token: str, reason: str) -> NoReturn:
    """Log why a run request is refused and raise a 404."""
    logger.warning("Refused run request, token %s: %s", mask_token(token), reason)
    # The same answer every time, so callers can't probe which tokens exist.
    raise HTTPException(status_code=404, detail="Run not found")


def _find_run(db: Session, token: str, lock: bool = False) -> Trace:
    """Return the token's run, or raise a 404 if the token is unknown or expired."""
    query = select(Trace).where(Trace.token_hash == hash_token(token))
    if lock:
        query = query.with_for_update()
    trace = db.scalar(query)
    if trace is None:
        _refuse(token, "unknown token")
    now = db.execute(select(func.now())).scalar_one()
    if trace.token_expires_at is None or trace.token_expires_at <= now:
        _refuse(token, "token expired")
    return trace


def _lock_run(db: Session, token: str, allowed_statuses: tuple[str, ...]) -> Trace:
    """Return the token's run with its row locked, or raise a 404 if it can't be used."""
    trace = _find_run(db, token, lock=True)
    if trace.status not in allowed_statuses:
        _refuse(token, f"run is {trace.status}")
    if trace.config.get("benchmark") not in BENCHMARKS:
        _refuse(token, "benchmark is no longer available")
    return trace


def _next_sequence(db: Session, trace: Trace) -> int:
    """Return the sequence number after the highest stored one, or 0 without spans."""
    highest = db.scalar(select(func.max(Span.sequence)).where(Span.trace_id == trace.id))
    return 0 if highest is None else highest + 1


@router.post("/connect", response_model=RunConnected, dependencies=[Depends(require_service_key)])
def connect_run(body: RunConnect, db: Annotated[Session, Depends(get_db)]):
    # Locked so that two agents connecting at once can't both set started_at.
    trace = _lock_run(db, body.token, allowed_statuses=("pending", "running"))

    if trace.status == "pending":
        trace.status = "running"
        trace.started_at = func.now()
    else:
        # The gateway connects once per run, so it has restarted.
        trace.gateway_restarts += 1
        logger.warning("Gateway reconnected to run %s, its fault draws started over", trace.id)
    trace.last_activity_at = func.now()
    next_sequence = _next_sequence(db, trace)
    db.commit()

    return RunConnected(
        id=trace.id,
        status=trace.status,
        seed=trace.seed,
        config=trace.config,
        expires_at=trace.token_expires_at,
        next_sequence=next_sequence,
        report_schema=BENCHMARKS[trace.config["benchmark"]].report_schema,
    )


@router.post("/status", response_model=RunStatus, dependencies=[Depends(require_service_key)])
def get_run_status(body: RunStatusCheck, db: Annotated[Session, Depends(get_db)]):
    # Must stay read-only: if a check counted as activity, the gateway's checks
    # would keep every run alive and the sweeper would never end one.
    trace = _find_run(db, body.token)
    return RunStatus(status=trace.status)


def _format_error(error: ValidationError) -> str:
    """Return ``path: message``, cut in the middle if it is too long.

    jsonschema puts the rejected value first and the reason last, so cutting the
    end would hide the reason.
    """
    text = f"{error.json_path}: {error.message}"
    if len(text) <= MAX_ERROR_LENGTH:
        return text
    marker = " ... "
    kept = (MAX_ERROR_LENGTH - len(marker)) // 2
    return f"{text[:kept]}{marker}{text[-kept:]}"


def _has_unstorable_text(value: Any) -> bool:
    """Whether any string has a character that PostgreSQL's JSONB rejects."""
    if isinstance(value, str):
        return any(char == "\0" or "\ud800" <= char <= "\udfff" for char in value)
    if isinstance(value, dict):
        return any(_has_unstorable_text(item) for pair in value.items() for item in pair)
    if isinstance(value, list):
        return any(_has_unstorable_text(item) for item in value)
    return False


def _report_errors(report: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    """Return what is wrong with a report, for the agent to fix. Empty if it is valid."""
    errors = sorted(Draft202012Validator(schema).iter_errors(report), key=lambda e: e.json_path)
    if errors:
        return [_format_error(error) for error in errors[:MAX_REPORT_ERRORS]]
    if _has_unstorable_text(report):
        return ["$: text must not contain null characters or unpaired surrogates"]
    return []


def _store_outcome(db: Session, run_id: UUID, benchmark: Benchmark, tool_calls: int) -> None:
    """Score a completed run. A failure is only logged, because the report is already stored."""
    try:
        trace = db.get_one(Trace, run_id)
        trace.outcome = score_run(trace, benchmark, tool_calls)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Scoring run %s failed", run_id)


@router.post("/report", response_model=ReportResult, dependencies=[Depends(require_service_key)])
def submit_report(body: RunReport, db: Annotated[Session, Depends(get_db)]):
    # Locked so that only one of several reports sent at once can be accepted.
    trace = _lock_run(db, body.token, allowed_statuses=("running", "completed"))
    benchmark = BENCHMARKS[trace.config["benchmark"]]
    attempts_left = MAX_INVALID_REPORTS - trace.report_attempts
    accepted = ReportResult(
        accepted=True, errors=[], attempts_left=attempts_left, status="completed"
    )

    if trace.status == "completed":
        # The gateway sends the same report again if it never got the answer.
        if trace.report != body.report:
            raise HTTPException(status_code=409, detail="A report was already accepted")
        # Scoring failed or was interrupted the first time.
        if trace.outcome is None:
            _store_outcome(db, trace.id, benchmark, body.tool_calls)
        return accepted

    errors = _report_errors(body.report, benchmark.report_schema)
    if errors:
        trace.report_attempts += 1
        attempts_left -= 1
        if attempts_left == 0:
            trace.status = "failed"
            trace.end_reason = "invalid_report"
            trace.ended_at = func.now()
        db.commit()
        return ReportResult(
            accepted=False, errors=errors, attempts_left=attempts_left, status=trace.status
        )

    run_id = trace.id
    trace.status = "completed"
    trace.end_reason = "report"
    trace.report = body.report
    trace.final_output = body.report["summary"]
    trace.ended_at = func.now()
    # Committed before scoring, so a scoring failure can't lose the report.
    db.commit()
    _store_outcome(db, run_id, benchmark, body.tool_calls)

    return accepted
