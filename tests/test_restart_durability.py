"""13. Workflow state survives an application restart (real PostgreSQL checkpointer).

Runner A pauses the workflow at the PRD gate and is shut down. A brand-new
runner B (new connection pool, new compiled graph -- nothing shared in
memory) receives the approval and continues from the persisted checkpoint."""
import pytest

from config.settings import settings
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import WorkflowRun
from sdlc_platform.services import approvals, features, workflow_actions
from sdlc_platform.services.auth import Principal
from sdlc_platform.workflow import runner as runner_module
from sdlc_platform.workflow.runner import WorkflowRunner

PM = Principal("pm1", frozenset({"pm"}))


@pytest.fixture
def postgres_checkpointer(monkeypatch):
    monkeypatch.setattr(settings, "workflow_checkpointer", "postgres")


async def test_workflow_resumes_after_restart(postgres_checkpointer, llm, jira, figma, monkeypatch):
    runner_a = WorkflowRunner()
    await runner_a.setup()
    monkeypatch.setattr(runner_module, "runner", runner_a)
    monkeypatch.setattr(workflow_actions, "runner", runner_a)
    with session_scope() as session:
        feature = features.create_feature(session, title="SIP pause durability", description="Pause an active SIP for a while " * 2,
                                          business_context="", reference_links=[], actor="pm1")
        fid = feature.id
    await workflow_actions.start_workflow(fid, PM)
    await runner_a.wait_idle(fid)
    await runner_a.close()  # "process restart"

    runner_b = WorkflowRunner()
    await runner_b.setup()
    monkeypatch.setattr(runner_module, "runner", runner_b)
    monkeypatch.setattr(workflow_actions, "runner", runner_b)
    await runner_b.recover()
    with session_scope() as session:
        artifact = approvals.get_artifact(session, fid, "prd")
        pending = approvals.pending_approval(session, artifact.id)
        approval_id, version_id = pending.id, pending.artifact_version_id
    await workflow_actions.decide(approval_id, decision="approved", feedback="", expected_version_id=version_id, principal=PM)
    await runner_b.wait_idle(fid)
    with session_scope() as session:
        run = session.query(WorkflowRun).filter_by(feature_id=fid).one()
        assert run.status == "waiting" and run.waiting_on == {"kind": "approval", "stage": "jira"}
        assert approvals.get_artifact(session, fid, "jira").current_version_id is not None
    await runner_b.close()


async def test_interrupted_run_is_recovered_on_startup(postgres_checkpointer, llm, jira, figma, monkeypatch):
    """A run marked 'running' when the process died is re-executed from its
    last checkpoint on startup, without duplicating the PRD version."""
    runner_a = WorkflowRunner()
    await runner_a.setup()
    monkeypatch.setattr(workflow_actions, "runner", runner_a)
    with session_scope() as session:
        fid = features.create_feature(session, title="SIP pause recovery", description="Pause an active SIP for a while " * 2,
                                      business_context="", reference_links=[], actor="pm1").id
    await workflow_actions.start_workflow(fid, PM)
    await runner_a.wait_idle(fid)
    with session_scope() as session:  # simulate a crash while the gate node was executing
        session.query(WorkflowRun).filter_by(feature_id=fid).update({"status": "running"})
    await runner_a.close()

    runner_b = WorkflowRunner()
    await runner_b.setup()
    await runner_b.recover()
    await runner_b.wait_idle(fid)
    with session_scope() as session:
        run = session.query(WorkflowRun).filter_by(feature_id=fid).one()
        assert run.status == "waiting" and run.waiting_on["stage"] == "prd"
        artifact = approvals.get_artifact(session, fid, "prd")
        assert len(artifact.versions) == 1
    await runner_b.close()


async def test_design_lanes_resume_independently_after_restart(postgres_checkpointer, llm, jira, figma, monkeypatch):
    """Both design lanes are checkpointed separately: after a restart, deciding
    the web design resumes only the web lane; mobile stays at its own gate."""
    runner_a = WorkflowRunner()
    await runner_a.setup()
    monkeypatch.setattr(runner_module, "runner", runner_a)
    monkeypatch.setattr(workflow_actions, "runner", runner_a)
    lead = Principal("lead1", frozenset({"tech_lead"}))
    with session_scope() as session:
        fid = features.create_feature(session, title="SIP pause design lanes", description="Pause an active SIP for a while " * 2,
                                      business_context="", reference_links=[], actor="pm1").id
    await workflow_actions.start_workflow(fid, PM)
    await runner_a.wait_idle(fid)
    for stage, principal in (("prd", PM), ("jira", lead)):
        with session_scope() as session:
            pending = approvals.pending_approval(session, approvals.get_artifact(session, fid, stage).id)
            approval_id, version_id = pending.id, pending.artifact_version_id
        await workflow_actions.decide(approval_id, decision="approved", feedback="", expected_version_id=version_id,
                                      principal=principal)
        await runner_a.wait_idle(fid)
    await runner_a.close()  # "process restart" with both design lanes paused at their gates

    runner_b = WorkflowRunner()
    await runner_b.setup()
    monkeypatch.setattr(runner_module, "runner", runner_b)
    monkeypatch.setattr(workflow_actions, "runner", runner_b)
    await runner_b.recover()
    designer = Principal("des1", frozenset({"designer"}))
    with session_scope() as session:
        pending = approvals.pending_approval(session, approvals.get_artifact(session, fid, "design_web").id)
        approval_id, version_id = pending.id, pending.artifact_version_id
    await workflow_actions.decide(approval_id, decision="changes_requested", feedback="Larger CTA",
                                  expected_version_id=version_id, principal=designer)
    await runner_b.wait_idle(fid)
    with session_scope() as session:
        runs = {r.lane: r for r in session.query(WorkflowRun).filter_by(feature_id=fid)}
        assert runs["design_web"].waiting_on == {"kind": "approval", "stage": "design_web"}
        assert runs["design_mobile"].waiting_on == {"kind": "approval", "stage": "design_mobile"}
        assert len(approvals.get_artifact(session, fid, "design_web").versions) == 2
        assert len(approvals.get_artifact(session, fid, "design_mobile").versions) == 1
    await runner_b.close()
