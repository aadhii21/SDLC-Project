"""Web and mobile design tracks: generate, revise, approve, reject, history.

Each design type is its own registry stage (design_web / design_mobile) with
its own artifact and workflow lane, so everything here is scoped to ONE type:
versions are numbered per type, feedback is stored on that type's versions
only, and approving or revising one type never touches the other.

All state is read from the database (artifact versions, approval requests,
Figma references); nothing is kept in memory.
"""
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import ApprovalRequest, Artifact, ArtifactVersion, FigmaReference, StageState
from sdlc_platform.services import approvals, workflow_actions
from sdlc_platform.services.auth import Principal
from sdlc_platform.services.errors import ConflictError, NotFoundError, ValidationFailedError
from sdlc_platform.services.logs import log_event
from sdlc_platform.workflow import stage_design
from sdlc_platform.workflow.registry import design_stage
from sdlc_platform.workflow.registry import stage as get_stage
from sdlc_platform.workflow.runner import runner

# ArtifactVersion.status -> approval status shown to reviewers
APPROVAL_STATUS = {"submitted": "pending_review", "draft": "draft", "approved": "approved", "rejected": "rejected",
                   "changes_requested": "changes_requested", "superseded": "superseded"}
# FigmaReference.status -> generation status shown to reviewers
GENERATION_STATUS = {"pending": "generating", "rendering": "generating", "completed": "generated",
                     "failed": "failed", "not_configured": "not_configured"}


def _ts(value) -> Optional[str]:
    return value.isoformat() if value else None


def _artifact(session: Session, feature_id: str, design_type: str) -> Optional[Artifact]:
    return approvals.get_artifact(session, feature_id, design_stage(design_type))


def _require_jira_approved(session: Session, feature_id: str) -> None:
    jira = approvals.get_artifact(session, feature_id, "jira")
    if jira is None or jira.approved_version_id is None:
        raise ConflictError("the Jira plan must be approved before designs can be generated")


def _version_type(version: ArtifactVersion) -> str:
    if version.source == "generated":
        return "initial"
    return "manual_edit" if version.source == "manual_edit" else "revision"


def _approval_status(version: ArtifactVersion, decision: Optional[ApprovalRequest]) -> str:
    """A version replaced by a newer one is stored as "superseded"; for the
    history, the reviewer's decision on it ("changes_requested", "rejected")
    says more. Versions replaced without any decision stay "superseded"."""
    if version.status == "superseded" and decision is not None and decision.decision:
        return "changes_requested" if decision.decision == "regenerate" else decision.decision
    return APPROVAL_STATUS.get(version.status, version.status)


def version_entry(version: ArtifactVersion, artifact: Artifact, design_type: str, ref: Optional[FigmaReference],
                  decision: Optional[ApprovalRequest]) -> dict:
    revision = (version.generation_context or {}).get("revision") or {}
    approved = decision if decision is not None and decision.decision == "approved" else None
    return {
        "id": version.id,
        "feature_id": artifact.feature_id,
        "design_type": design_type,
        "version_number": version.version_number,
        "version_type": _version_type(version),
        "source": version.source,
        "change_summary": version.change_summary,
        "generation_status": GENERATION_STATUS.get(ref.status, ref.status) if ref else "not_rendered",
        "generation_error": ref.error if ref else None,
        "approval_status": _approval_status(version, decision),
        "revision_feedback": revision.get("feedback") or [],
        "decision_feedback": decision.feedback if decision is not None else None,
        "figma_file_url": ref.file_url if ref else None,
        "figma_page_url": ref.page_url if ref else None,
        "figma_page_id": ref.page_node_id if ref else None,
        "figma_page_name": ref.page_name if ref else None,
        "figma_verified": bool(ref and ref.verified),
        "generated_at": _ts(version.created_at),
        "created_by": version.created_by,
        "approved_at": _ts(approved.decided_at) if approved else None,
        "approved_by": approved.decided_by if approved else None,
        "approved_without_figma_render": bool(approved and (approved.external_reference or {}).get("approved_without_figma_render")),
        "is_latest": version.id == artifact.current_version_id,
        "is_latest_approved": version.id == artifact.approved_version_id,
    }


def _history(session: Session, artifact: Artifact, design_type: str) -> List[dict]:
    versions = session.scalars(select(ArtifactVersion).where(ArtifactVersion.artifact_id == artifact.id)
                               .order_by(ArtifactVersion.version_number.desc())).all()
    version_ids = [v.id for v in versions]
    refs: Dict[str, FigmaReference] = {r.artifact_version_id: r for r in session.scalars(
        select(FigmaReference).where(FigmaReference.artifact_version_id.in_(version_ids)))}
    decisions: Dict[str, ApprovalRequest] = {}
    for request in session.scalars(select(ApprovalRequest).where(ApprovalRequest.artifact_id == artifact.id,
                                                                 ApprovalRequest.decision.isnot(None))
                                   .order_by(ApprovalRequest.decided_at)):
        decisions[request.artifact_version_id] = request  # latest decision per version wins
    return [version_entry(v, artifact, design_type, refs.get(v.id), decisions.get(v.id)) for v in versions]


def track(session: Session, feature_id: str, design_type: str, principal: Principal) -> dict:
    """Everything one design section of the UI needs, from persisted state."""
    stage_key = design_stage(design_type)
    stage_def = get_stage(stage_key)
    artifact = _artifact(session, feature_id, design_type)
    state = session.scalar(select(StageState).where(StageState.feature_id == feature_id, StageState.stage == stage_key))
    run = runner.active_run(session, feature_id, stage_def.lane)
    jira = approvals.get_artifact(session, feature_id, "jira")
    history = _history(session, artifact, design_type) if artifact else []
    pending = approvals.pending_approval(session, artifact.id) if artifact else None
    lane_idle = run is None
    return {
        "design_type": design_type,
        "stage": stage_key,
        "title": stage_def.title,
        "status": state.status if state else "pending",
        "detail": state.detail if state else None,
        "artifact_id": artifact.id if artifact else None,
        "run": {"id": run.id, "status": run.status, "waiting_on": run.waiting_on} if run else None,
        "can_review": principal.has_any(stage_def.reviewer_roles),
        "can_generate": bool(jira and jira.approved_version_id) and lane_idle,
        "can_revise": artifact is not None and artifact.current_version_id is not None and (pending is not None or lane_idle),
        "pending_approval_id": pending.id if pending else None,
        "latest_version_id": artifact.current_version_id if artifact else None,
        "latest_approved_version_id": artifact.approved_version_id if artifact else None,
        "latest_approved": next((v for v in history if v["is_latest_approved"]), None),
        "versions": history,
    }


def version_detail(session: Session, feature_id: str, design_type: str, version_id: str) -> dict:
    artifact = _artifact(session, feature_id, design_type)
    version = session.get(ArtifactVersion, version_id)
    if artifact is None or version is None or version.artifact_id != artifact.id:
        raise NotFoundError(f"{design_type} design version {version_id} not found")
    entry = next(v for v in _history(session, artifact, design_type) if v["id"] == version_id)
    ref = session.scalar(select(FigmaReference).where(FigmaReference.artifact_version_id == version_id))
    return {**entry, "content": version.content, "evaluation": version.evaluation,
            "frames": ref.frames if ref else [], "figma_warnings": ref.warnings if ref else []}


def latest_approved(session: Session, feature_id: str, design_type: str) -> dict:
    artifact = _artifact(session, feature_id, design_type)
    if artifact is None or artifact.approved_version_id is None:
        raise NotFoundError(f"no approved {design_type} design yet")
    return version_detail(session, feature_id, design_type, artifact.approved_version_id)


# --- actions -----------------------------------------------------------------------------

async def generate(feature_id: str, design_type: str, principal: Principal) -> dict:
    """First version of a design type, or -- once its previous review cycle
    ended (approved or rejected) -- a fresh new version that still takes that
    type's recorded feedback into account. Never overwrites a version."""
    stage_key = design_stage(design_type)
    stage_def = get_stage(stage_key)
    principal.require(stage_def.reviewer_roles, f"generate {stage_def.title}")
    with session_scope() as session:
        _require_jira_approved(session, feature_id)
        run = runner.active_run(session, feature_id, stage_def.lane)
        if run is not None:
            raise ConflictError(_busy_message(stage_def.title, run.status, run.waiting_on))
        artifact = _artifact(session, feature_id, design_type)
        has_versions = artifact is not None and artifact.current_version_id is not None
    if has_versions:
        run_id = await runner.start(feature_id, start_stage=stage_key, entry_mode="revise", actor=principal.user_id,
                                    decision={"decision": "regenerate", "target_screens": []})
    else:
        run_id = await runner.start(feature_id, start_stage=stage_key, entry_mode="generate", actor=principal.user_id)
    return {"run_id": run_id, "design_type": design_type}


async def revise(feature_id: str, design_type: str, *, feedback: str, target_screens: List[str],
                 principal: Principal) -> dict:
    """New revision of THIS design type from reviewer feedback.

    * latest version awaiting review -> recorded as "changes requested" on it
      (the waiting gate routes to revise);
    * review cycle already ended (approved/rejected) -> the feedback is stored
      as a change request on the latest version and a revision run starts.
    """
    if not feedback.strip():
        raise ValidationFailedError("describe what should change in the design")
    stage_key = design_stage(design_type)
    stage_def = get_stage(stage_key)
    principal.require(stage_def.reviewer_roles, f"revise {stage_def.title}")
    with session_scope() as session:
        artifact = _artifact(session, feature_id, design_type)
        if artifact is None or artifact.current_version_id is None:
            raise ConflictError(f"no {design_type} design yet -- generate it first")
        pending = approvals.pending_approval(session, artifact.id)
        if pending is None:
            run = runner.active_run(session, feature_id, stage_def.lane)
            if run is not None:
                raise ConflictError(_busy_message(stage_def.title, run.status, run.waiting_on))
            approvals.add_comment(session, artifact.id, author=principal.user_id, body=feedback, kind="change_request")
            log_event(session, feature_id, f"{stage_key}.revision_requested",
                      f"{stage_def.title}: revision requested by {principal.user_id}", stage=stage_key,
                      actor=principal.user_id, data={"feedback": feedback[:2000]})
        approval_id = pending.id if pending else None
        version_id = pending.artifact_version_id if pending else None
    if approval_id:
        return await workflow_actions.decide(approval_id, decision="changes_requested", feedback=feedback,
                                             expected_version_id=version_id, principal=principal,
                                             target_screens=target_screens)
    run_id = await runner.start(feature_id, start_stage=stage_key, entry_mode="revise", actor=principal.user_id,
                                decision={"decision": "changes_requested", "target_screens": target_screens})
    return {"run_id": run_id, "design_type": design_type}


async def decide_version(feature_id: str, design_type: str, version_id: str, *, decision: str, feedback: str = "",
                         allow_spec_only: bool = False, principal: Principal) -> dict:
    """Approve or reject one specific version. Only the latest version that
    is awaiting review can be decided; older versions are kept as history."""
    with session_scope() as session:
        artifact = _artifact(session, feature_id, design_type)
        if artifact is None:
            raise NotFoundError(f"no {design_type} design yet")
        version = session.get(ArtifactVersion, version_id)
        if version is None or version.artifact_id != artifact.id:
            raise NotFoundError(f"{design_type} design version {version_id} not found")
        pending = approvals.pending_approval(session, artifact.id)
        if pending is None or pending.artifact_version_id != version_id:
            raise ConflictError(f"v{version.version_number} is not awaiting review -- only the latest version "
                                f"awaiting review can be {decision}")
        approval_id = pending.id
    return await workflow_actions.decide(approval_id, decision=decision, feedback=feedback,
                                         expected_version_id=version_id, principal=principal,
                                         allow_spec_only=allow_spec_only)


async def render(feature_id: str, design_type: str, principal: Principal) -> dict:
    """Retry the Figma render of the latest version. A completed page is never
    rebuilt; a render already in progress is not started twice."""
    stage_def = get_stage(design_stage(design_type))
    principal.require(stage_def.reviewer_roles, f"render {stage_def.title}")
    with session_scope() as session:
        artifact = _artifact(session, feature_id, design_type)
        if artifact is None or artifact.current_version_id is None:
            raise NotFoundError(f"no {design_type} design version to render")
        version_id = artifact.current_version_id
    await stage_design.render_version(feature_id, version_id)
    with session_scope() as session:
        return version_detail(session, feature_id, design_type, version_id)


def _busy_message(title: str, status: str, waiting_on: Optional[dict]) -> str:
    waiting_on = waiting_on or {}
    if status == "running":
        return f"{title} is being generated -- wait for it to finish"
    if waiting_on.get("kind") == "retry":
        return f"{title}: the last step failed -- retry it instead"
    return f"{title} has a version awaiting review -- approve, reject or revise it"
