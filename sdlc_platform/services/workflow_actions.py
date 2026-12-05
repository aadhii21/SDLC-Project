"""User actions that touch both the approval engine and the running workflow.
Each action commits the DB change first (the source of truth), then nudges
the workflow; if the nudge is lost, runner.reconcile() catches up."""
from typing import List, Optional

from sqlalchemy import select

from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import ApprovalRequest, Feature, WorkflowRun
from sdlc_platform.services import approvals, history
from sdlc_platform.services.auth import Principal
from sdlc_platform.services.errors import ConflictError, NotFoundError
from sdlc_platform.services.logs import log_event
from sdlc_platform.workflow.registry import lane_of
from sdlc_platform.workflow.registry import stage as get_stage
from sdlc_platform.workflow.runner import runner

# Entry point for a lane that has a decision recorded but no run waiting for it.
_ORPHAN_ENTRY = {"approved": "approved", "changes_requested": "revise", "regenerate": "revise"}


async def start_workflow(feature_id: str, principal: Principal) -> str:
    principal.require({"pm"}, "start a workflow")
    with session_scope() as session:
        feature = session.get(Feature, feature_id)
        if feature is None:
            raise NotFoundError(f"feature {feature_id} not found")
        if session.scalar(select(WorkflowRun).where(WorkflowRun.feature_id == feature_id)):
            raise ConflictError("workflow already started for this feature")
        feature.status = "in_progress"
    return await runner.start(feature_id, start_stage="prd", actor=principal.user_id)


async def decide(approval_id: str, *, decision: str, feedback: str, expected_version_id: str, principal: Principal,
                 target_screens: Optional[List[str]] = None, allow_spec_only: bool = False) -> dict:
    with session_scope() as session:
        approval = session.get(ApprovalRequest, approval_id)
        if approval is None:
            raise NotFoundError(f"approval {approval_id} not found")
        stage_def = get_stage(approval.stage)
        principal.require(stage_def.reviewer_roles, f"decide on {stage_def.title}")
        precondition = None
        if stage_def.approval_precondition:
            options = {"allow_spec_only": allow_spec_only}
            precondition = lambda version: stage_def.approval_precondition(session, version, options)  # noqa: E731
        result = approvals.decide(session, approval_id, decision=decision, actor=principal.user_id,
                                  expected_version_id=expected_version_id, feedback=feedback, precondition=precondition)
        if allow_spec_only and decision == "approved":
            result.approval.external_reference = {"approved_without_figma_render": True}
        feature = session.get(Feature, approval.feature_id)
        if not result.repeated:
            history.record_decision(session, feature, result.artifact, result.version, decision, feedback, principal.user_id)
            log_event(session, feature.id, f"{approval.stage}.decision",
                      f"{stage_def.title} v{result.version.version_number}: {decision} by {principal.user_id}",
                      stage=approval.stage, actor=principal.user_id, data={"feedback": feedback[:2000]} if feedback else None)
        feature_id, stage = feature.id, approval.stage
    if not result.repeated:
        await _advance(feature_id, stage, decision, target_screens or [], principal)
    return {"approval_id": approval_id, "status": result.approval.status, "repeated": result.repeated}


async def _advance(feature_id: str, stage: str, decision: str, target_screens: List[str], principal: Principal) -> None:
    """Move the stage's lane forward after a recorded decision: resume the
    run waiting at its gate; if the resume was lost, reconcile; if no run of
    that lane exists at all, start one at the right node."""
    try:
        await runner.resume(feature_id, kind="approval", stage=stage, value={"target_screens": target_screens})
        return
    except ConflictError:
        if await runner.reconcile(feature_id, lane_of(stage)):
            return
    with session_scope() as session:
        lane_active = runner.active_run(session, feature_id, lane_of(stage)) is not None
    entry = _ORPHAN_ENTRY.get(decision)
    if not lane_active and entry:
        await runner.start(feature_id, start_stage=stage, entry_mode=entry, actor=principal.user_id,
                           decision={"decision": decision, "target_screens": target_screens})


async def edit_artifact(artifact_id: str, *, base_version_id: str, content: dict, change_summary: str,
                        principal: Principal) -> dict:
    with session_scope() as session:
        artifact = approvals.require_artifact(session, artifact_id)
        stage_def = get_stage(artifact.stage)
        principal.require(stage_def.reviewer_roles, f"edit {stage_def.title}")
        if runner.is_busy(artifact.feature_id, stage_def.lane):
            raise ConflictError(f"{stage_def.title} is executing a step -- wait until it pauses")
        was_approved = artifact.approved_version_id is not None
        version = approvals.edit_version(session, artifact_id, base_version_id=base_version_id, content=content,
                                         actor=principal.user_id, change_summary=change_summary,
                                         validator=stage_def.validate, retain_approval=stage_def.retain_approval)
        created = version.id != base_version_id
        feature_id, stage = artifact.feature_id, artifact.stage
        if created:
            note = "" if not was_approved else (
                " (needs approval; the previously approved version stays the approved reference)"
                if stage_def.retain_approval else " (approval invalidated; re-approval required)")
            log_event(session, feature_id, f"{stage}.edited",
                      f"{stage_def.title} edited by {principal.user_id} -> v{version.version_number}{note}",
                      stage=stage, actor=principal.user_id)
            run = runner.active_run(session, feature_id, stage_def.lane)
            waiting_here = run is not None and (run.waiting_on or {}).get("stage") == stage and \
                (run.waiting_on or {}).get("kind") == "approval"
        version_id = version.id
    if created and not waiting_here:
        # The stage already passed (or failed): restart the workflow at this stage's gate.
        await runner.start(feature_id, start_stage=stage, entry_mode="review", actor=principal.user_id)
    return {"version_id": version_id, "created": created}


async def regenerate(feature_id: str, stage: str, *, feedback: str, principal: Principal,
                     target_screens: Optional[List[str]] = None) -> dict:
    with session_scope() as session:
        artifact = approvals.get_artifact(session, feature_id, stage)
        if artifact is None:
            raise NotFoundError(f"{stage} has no artifact yet")
        pending = approvals.pending_approval(session, artifact.id)
        if pending is None:
            raise ConflictError(f"{stage} is not awaiting review")
        approval_id, version_id = pending.id, pending.artifact_version_id
    return await decide(approval_id, decision="regenerate", feedback=feedback, expected_version_id=version_id,
                        principal=principal, target_screens=target_screens)


async def retry(feature_id: str, stage: str, principal: Principal) -> str:
    principal.require(get_stage(stage).reviewer_roles, f"retry {stage}")
    return await runner.resume(feature_id, kind="retry", stage=stage)
