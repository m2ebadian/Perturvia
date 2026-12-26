"""Ends gateway runs whose agent never submitted a report."""

import asyncio
import logging
import os
from datetime import timedelta

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.database.session import get_session_factory
from app.models.trace import Trace

logger = logging.getLogger(__name__)

ENABLED_ENV_VAR = "PERTURVIA_SWEEPER_ENABLED"
INACTIVE_AFTER_ENV_VAR = "PERTURVIA_INACTIVE_AFTER_S"
DEFAULT_INACTIVE_AFTER_S = 600

SWEEP_INTERVAL_S = 60


def sweeper_enabled() -> bool:
    return os.getenv(ENABLED_ENV_VAR, "").strip().lower() != "false"


def inactive_after() -> timedelta:
    """Return how long a run may be inactive before it is ended.

    Raises:
        ValueError: If the environment variable is not a positive number.
    """
    seconds = float(os.getenv(INACTIVE_AFTER_ENV_VAR, "").strip() or DEFAULT_INACTIVE_AFTER_S)
    if not seconds > 0:
        raise ValueError(f"{INACTIVE_AFTER_ENV_VAR} must be positive")
    return timedelta(seconds=seconds)


def end_inactive_runs(db: Session, inactive_after: timedelta) -> int:
    """End inactive and expired gateway runs, and return how many were ended.

    Each update checks the status again once it has the row lock, so two API
    processes can't end the same run twice.
    """
    is_inactive = Trace.last_activity_at < func.now() - inactive_after
    is_expired = Trace.token_expires_at <= func.now()
    rules = [
        ("running", is_inactive, "no_report", "inactive"),
        ("running", is_expired, "no_report", "token_expired"),
        ("pending", is_expired, "expired", "token_expired"),
    ]

    ended = 0
    for status, condition, new_status, end_reason in rules:
        result = db.execute(
            update(Trace)
            # SDK traces have no token and no time limit.
            .where(Trace.token_hash.is_not(None), Trace.status == status, condition)
            .values(status=new_status, end_reason=end_reason, ended_at=func.now())
            .execution_options(synchronize_session=False)
        )
        ended += result.rowcount
    db.commit()
    return ended


def _sweep(inactive_after: timedelta) -> None:
    with get_session_factory()() as db:
        ended = end_inactive_runs(db, inactive_after)
    if ended:
        logger.info("Ended %d runs that never reported", ended)


async def run_sweeper(inactive_after: timedelta) -> None:
    """Sweep every minute until cancelled. Errors are logged and never stop the loop."""
    while True:
        try:
            await asyncio.to_thread(_sweep, inactive_after)
        except Exception:
            logger.exception("Ending inactive runs failed")
        await asyncio.sleep(SWEEP_INTERVAL_S)
