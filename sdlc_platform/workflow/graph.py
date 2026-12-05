"""LangGraph workflow built from the stage registry.

Every stage -- PRD, Jira, Web design, Mobile design -- gets the same six
nodes from the same factories. Stages are grouped in lanes (registry.py);
each workflow run executes ONE lane on its own LangGraph thread, so the web
and mobile design lanes have fully separate checkpoints, state and gates.

Per stage:  generate -> gate --approved--> approved --(next stage | complete)
                          |--changes_requested/regenerate--> revise -> gate
                          |--rejected--> rejected -> END
            generate/revise/approved failures -> failed (interrupt; retry resumes the failed node)
Lane end:   the last stage's approved node starts the lanes listed in its
            `then_start` (Jira -> web + mobile design), idempotently.

Graph state holds ids + routing only. Content, versions and approval
decisions are read from PostgreSQL inside nodes (single source of truth);
a gate resumes only when the DB shows a decided approval for the CURRENT
version, so a stale or forged resume can't advance the workflow.
"""
import logging
from typing import Optional

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select
from typing_extensions import TypedDict

from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import ArtifactVersion, Feature
from sdlc_platform.services import approvals
from sdlc_platform.services.errors import ConflictError
from sdlc_platform.services.logs import log_event
from sdlc_platform.workflow.registry import STAGES, next_stage
from sdlc_platform.workflow.stage_base import RevisionRequest, StageContext, StageDefinition
from sdlc_platform.workflow.status import set_stage

logger = logging.getLogger(__name__)


class WorkflowState(TypedDict, total=False):
    feature_id: str
    run_id: str
    start_stage: str
    entry_mode: str  # generate | review | revise | approved
    seq: int
    decision: Optional[dict]
    retry_target: Optional[str]
    error: Optional[str]


def _ctx(state: WorkflowState, stage: str) -> tuple[StageContext, int]:
    seq = state.get("seq", 0) + 1
    return StageContext(state["feature_id"], state["run_id"], stage, f"{state['run_id']}:{seq}"), seq


def _version_for_op(session, artifact, op_key: str) -> Optional[ArtifactVersion]:
    """Crash recovery: if this exact node execution already stored a version,
    reuse it instead of calling the LLM again."""
    if artifact is None:
        return None
    return next((v for v in session.scalars(select(ArtifactVersion).where(ArtifactVersion.artifact_id == artifact.id))
                 if (v.generation_context or {}).get("op_key") == op_key), None)


def _failure(state, seq: int, stage: str, target: str, error: Exception, event: str) -> dict:
    message = f"{type(error).__name__}: {error}"
    with session_scope() as session:
        set_stage(session, state["feature_id"], stage, "failed", detail=message[:2000], run_id=state["run_id"])
        log_event(session, state["feature_id"], event, message, stage=stage, level="error", run_id=state["run_id"])
    logger.exception("%s failed for feature %s", target, state["feature_id"], exc_info=error)
    return {"seq": seq, "error": message[:2000], "retry_target": target}


async def _store(stage_def: StageDefinition, ctx: StageContext, output, source: str) -> str:
    with session_scope() as session:
        artifact = approvals.ensure_artifact(session, ctx.feature_id, stage_def.key, stage_def.artifact_kind)
        version = approvals.add_version(
            session, artifact, output.content, source=source, created_by=f"ai:{stage_def.key}",
            change_summary=output.change_summary, generation_context=output.generation_context, evaluation=output.evaluation,
            retain_approval=stage_def.retain_approval,
        )
        set_stage(session, ctx.feature_id, stage_def.key, "awaiting_review", run_id=ctx.run_id,
                  detail=f"v{version.version_number} ready for review")
        log_event(session, ctx.feature_id, f"{stage_def.key}.version_created",
                  f"{stage_def.title} v{version.version_number} ({output.change_summary})", stage=stage_def.key, run_id=ctx.run_id)
        version_id = version.id
    if stage_def.after_version_saved:
        await stage_def.after_version_saved(ctx.feature_id, version_id)
    return version_id


def make_generate(stage_def: StageDefinition):
    key = stage_def.key

    async def generate(state: WorkflowState) -> dict:
        ctx, seq = _ctx(state, key)
        with session_scope() as session:
            artifact = approvals.get_artifact(session, ctx.feature_id, key)
            done = _version_for_op(session, artifact, ctx.op_key)
            has_versions = bool(artifact and artifact.current_version_id)
            if done is None:
                set_stage(session, ctx.feature_id, key, "generating", run_id=ctx.run_id, count_attempt=True)
                log_event(session, ctx.feature_id, f"{key}.generating", f"Generating {stage_def.title}", stage=key, run_id=ctx.run_id)
            done_id = done.id if done else None
        if done_id:
            if stage_def.after_version_saved:
                await stage_def.after_version_saved(ctx.feature_id, done_id)
            return {"seq": seq, "error": None, "retry_target": None}
        try:
            if has_versions:  # re-entered after an upstream artifact was re-approved
                output = await stage_def.revise(ctx, RevisionRequest(
                    mode="upstream_changed", feedback=["An upstream stage was re-approved with changes; keep this artifact consistent."]))
                await _store(stage_def, ctx, output, "revision")
            else:
                output = await stage_def.generate(ctx)
                await _store(stage_def, ctx, output, "generated")
        except Exception as error:
            return _failure(state, seq, key, f"{key}_generate", error, f"{key}.generation_failed")
        return {"seq": seq, "error": None, "retry_target": None}

    return generate


def make_revise(stage_def: StageDefinition):
    key = stage_def.key

    async def revise(state: WorkflowState) -> dict:
        ctx, seq = _ctx(state, key)
        decision = state.get("decision") or {}
        with session_scope() as session:
            artifact = approvals.get_artifact(session, ctx.feature_id, key)
            done = _version_for_op(session, artifact, ctx.op_key)
            if done is None:
                feedback = approvals.revision_feedback(session, artifact)
                manual = approvals.manual_edit_summary(session, artifact)
                artifact.status = "revision_in_progress"
                set_stage(session, ctx.feature_id, key, "revision_in_progress", run_id=ctx.run_id, count_attempt=True)
                log_event(session, ctx.feature_id, f"{key}.revising",
                          f"Revising {stage_def.title} ({decision.get('decision')}; {len(feedback)} feedback item(s))",
                          stage=key, run_id=ctx.run_id)
            done_id = done.id if done else None
        if done_id:
            if stage_def.after_version_saved:
                await stage_def.after_version_saved(ctx.feature_id, done_id)
            return {"seq": seq, "error": None, "retry_target": None}
        mode = "regenerate" if decision.get("decision") == "regenerate" else "changes_requested"
        try:
            output = await stage_def.revise(ctx, RevisionRequest(
                mode=mode, feedback=feedback, manual_edits=manual, target_screens=decision.get("target_screens") or []))
            await _store(stage_def, ctx, output, "regenerated" if mode == "regenerate" else "revision")
        except Exception as error:
            with session_scope() as session:
                artifact = approvals.get_artifact(session, ctx.feature_id, key)
                artifact.status = "changes_requested"
            return _failure(state, seq, key, f"{key}_revise", error, f"{key}.revision_failed")
        return {"seq": seq, "error": None, "retry_target": None}

    return revise


def make_gate(stage_def: StageDefinition):
    key = stage_def.key

    def gate(state: WorkflowState) -> dict:
        resume = interrupt({"kind": "approval", "stage": key}) or {}
        with session_scope() as session:
            artifact = approvals.get_artifact(session, state["feature_id"], key)
            latest = approvals.decided_for_current(session, artifact)
            if latest is None:
                return {"decision": None}  # nothing decided for the current version -> wait again
            return {"decision": {"stage": key, "decision": latest.decision, "approval_id": latest.id,
                                 "target_screens": resume.get("target_screens") or []}}

    return gate


def make_approved(stage_def: StageDefinition):
    key = stage_def.key
    following = next_stage(key)

    async def approved(state: WorkflowState) -> dict:
        ctx, seq = _ctx(state, key)
        with session_scope() as session:
            artifact = approvals.get_artifact(session, ctx.feature_id, key)
            version_id = artifact.approved_version_id
            if version_id is None or version_id != artifact.current_version_id:  # a newer version arrived meanwhile
                return {"seq": seq, "decision": None, "error": "approval invalidated", "retry_target": f"{key}_gate"}
            set_stage(session, ctx.feature_id, key, "executing" if stage_def.on_approved else "approved", run_id=ctx.run_id)
        if stage_def.on_approved:
            try:
                summary = await stage_def.on_approved(ctx, version_id)
            except Exception as error:
                return _failure(state, seq, key, f"{key}_approved", error, f"{key}.post_approval_failed")
            with session_scope() as session:
                log_event(session, ctx.feature_id, f"{key}.post_approval", summary, stage=key, run_id=ctx.run_id)
        with session_scope() as session:
            set_stage(session, ctx.feature_id, key, "completed", run_id=ctx.run_id)
            if following is None and session.get(Feature, ctx.feature_id).status == "completed":
                log_event(session, ctx.feature_id, "workflow.completed", "All required stages approved", run_id=ctx.run_id)
        if following is None:
            await _start_lanes(stage_def, ctx)
        return {"seq": seq, "decision": None, "error": None, "retry_target": None}

    return approved


async def _start_lanes(stage_def: StageDefinition, ctx: StageContext) -> None:
    """Hand off to the lanes that follow this one (Jira -> web + mobile design).

    Each lane gets its own run. `triggered_by` makes the hand-off idempotent:
    re-executing this node after a crash finds the runs it already started."""
    if not stage_def.then_start:
        return
    from sdlc_platform.workflow import runner as runner_module  # runner imports this module

    for start_stage in stage_def.then_start:
        try:
            await runner_module.runner.start(ctx.feature_id, start_stage=start_stage, actor="workflow",
                                             triggered_by=f"{ctx.op_key}:{start_stage}")
        except ConflictError as error:  # that lane is mid-step; its reviewers can revise once it pauses
            with session_scope() as session:
                log_event(session, ctx.feature_id, f"{start_stage}.not_started", f"Could not start {start_stage}: {error}",
                          stage=start_stage, level="warning", run_id=ctx.run_id)


def make_rejected(stage_def: StageDefinition):
    def rejected(state: WorkflowState) -> dict:
        stopped = "workflow stopped" if stage_def.lane == "main" else "generate or revise to create a new version"
        with session_scope() as session:
            set_stage(session, state["feature_id"], stage_def.key, "rejected", run_id=state["run_id"])
            log_event(session, state["feature_id"], f"{stage_def.key}.rejected", f"{stage_def.title} rejected; {stopped}",
                      stage=stage_def.key, run_id=state["run_id"])
        return {}

    return rejected


def make_failed(stage_def: StageDefinition):
    def failed(state: WorkflowState) -> dict:
        interrupt({"kind": "retry", "stage": stage_def.key, "target": state.get("retry_target"), "error": state.get("error")})
        return {"error": None}

    return failed


def build_graph() -> StateGraph:
    graph = StateGraph(WorkflowState)
    for stage_def in STAGES:
        k = stage_def.key
        graph.add_node(f"{k}_generate", make_generate(stage_def))
        graph.add_node(f"{k}_gate", make_gate(stage_def))
        graph.add_node(f"{k}_revise", make_revise(stage_def))
        graph.add_node(f"{k}_approved", make_approved(stage_def))
        graph.add_node(f"{k}_rejected", make_rejected(stage_def))
        graph.add_node(f"{k}_failed", make_failed(stage_def))
        following = next_stage(k)
        after_approval = f"{following.key}_generate" if following else "complete"

        graph.add_conditional_edges(f"{k}_generate", lambda s, k=k: f"{k}_failed" if s.get("error") else f"{k}_gate")
        graph.add_conditional_edges(f"{k}_revise", lambda s, k=k: f"{k}_failed" if s.get("error") else f"{k}_gate")
        graph.add_conditional_edges(f"{k}_gate", lambda s, k=k: {
            None: f"{k}_gate", "approved": f"{k}_approved", "changes_requested": f"{k}_revise",
            "regenerate": f"{k}_revise", "rejected": f"{k}_rejected",
        }[(s.get("decision") or {}).get("decision")])
        graph.add_conditional_edges(f"{k}_approved", lambda s, k=k, nxt=after_approval: (
            s.get("retry_target") if s.get("retry_target") == f"{k}_gate" else f"{k}_failed" if s.get("error") else nxt))
        graph.add_conditional_edges(f"{k}_failed", lambda s, k=k: s.get("retry_target") or f"{k}_generate")
        graph.add_edge(f"{k}_rejected", END)

    graph.add_node("complete", lambda state: {})
    graph.add_edge("complete", END)
    graph.add_conditional_edges(START, _entry)
    return graph


_ENTRY_NODE = {"generate": "generate", "review": "gate", "revise": "revise", "approved": "approved"}


def _entry(state: WorkflowState) -> str:
    """generate = fresh stage; review = re-open the gate for an edited
    artifact; revise = new revision of a stage whose run already ended
    (rejected or approved), using its recorded feedback; approved = re-run
    post-approval actions."""
    return f"{state['start_stage']}_{_ENTRY_NODE[state.get('entry_mode', 'generate')]}"
