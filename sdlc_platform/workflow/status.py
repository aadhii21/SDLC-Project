"""Stage + feature status bookkeeping (persisted; the UI only reads these).

Stages in different lanes (e.g. web and mobile design) progress in parallel,
so the feature status is derived from ALL stage states, by urgency, rather
than from whichever stage changed last.
"""
from typing import Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from config.settings import settings
from sdlc_platform.db.models import Feature, StageState

_FAILED = {"failed", "blocked"}
_NEEDS_REVIEW = {"awaiting_review"}
_NEEDS_REVISION = {"revision_in_progress", "changes_requested"}
_BUSY = {"pending", "generating", "executing", "waiting_external", "approved"}


def set_stage(session: Session, feature_id: str, stage: str, status: str, *, detail: Optional[str] = None,
              run_id: Optional[str] = None, count_attempt: bool = False) -> StageState:
    state = session.scalar(select(StageState).where(StageState.feature_id == feature_id, StageState.stage == stage))
    if state is None:
        state = StageState(feature_id=feature_id, stage=stage, attempts=0)
        session.add(state)
    state.status = status
    state.detail = detail
    if run_id:
        state.run_id = run_id
    if count_attempt:
        state.attempts = (state.attempts or 0) + 1
    session.flush()
    feature = session.get(Feature, feature_id)
    feature.current_stage = stage
    refresh_feature(session, feature_id)
    return state


def derive_feature_status(states: Dict[str, str]) -> str:
    """Feature status from {stage key: stage status}.

    * a rejected main-lane stage (PRD / Jira) stops the feature -> rejected;
    * otherwise the most urgent state wins: failed > awaiting approval >
      revision requested (incl. a rejected design, which needs a new version) > in progress;
    * completed once every main-lane stage and every required design type is completed.
    """
    from sdlc_platform.workflow.registry import DESIGN_STAGES, STAGES  # registry imports stage modules

    known = {s.key: s for s in STAGES}
    statuses = {key: value for key, value in states.items() if key in known}
    if any(statuses.get(s.key) == "rejected" for s in STAGES if s.lane == "main"):
        return "rejected"
    values = set(statuses.values())
    if values & _FAILED:
        return "failed"
    if values & _NEEDS_REVIEW:
        return "awaiting_approval"
    if values & _NEEDS_REVISION or "rejected" in values:
        return "revision_requested"
    required = [s.key for s in STAGES if s.lane == "main"] + [
        DESIGN_STAGES[t] for t in settings.csv(settings.design_required_types) if t in DESIGN_STAGES]
    if all(statuses.get(key) == "completed" for key in required):
        return "completed"
    return "in_progress"


def refresh_feature(session: Session, feature_id: str) -> str:
    states = {s.stage: s.status for s in session.scalars(select(StageState).where(StageState.feature_id == feature_id))}
    feature = session.get(Feature, feature_id)
    feature.status = derive_feature_status(states)
    if feature.status == "completed":
        feature.current_stage = "done"
    session.flush()
    return feature.status


def mark_feature(session: Session, feature_id: str, status: str, stage: Optional[str] = None) -> None:
    feature = session.get(Feature, feature_id)
    feature.status = status
    if stage is not None:
        feature.current_stage = stage
