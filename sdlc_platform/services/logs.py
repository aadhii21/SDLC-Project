"""Execution log -- the audit trail shown in each feature workspace."""
import logging
from typing import Optional

from sqlalchemy.orm import Session

from sdlc_platform.db.models import ExecutionLog
from sdlc_platform.services.security import scrub_secrets

logger = logging.getLogger("sdlc_platform")


def log_event(
    session: Session,
    feature_id: str,
    event: str,
    message: str,
    *,
    stage: Optional[str] = None,
    level: str = "info",
    actor: str = "system",
    run_id: Optional[str] = None,
    data: Optional[dict] = None,
) -> ExecutionLog:
    message = scrub_secrets(message)
    entry = ExecutionLog(
        feature_id=feature_id, run_id=run_id, stage=stage, level=level, event=event,
        message=message[:4000], actor=actor, data=data or {},
    )
    session.add(entry)
    getattr(logger, "error" if level == "error" else "warning" if level == "warning" else "info")(
        "[%s] %s %s: %s", feature_id[:8], stage or "-", event, message[:300]
    )
    return entry
