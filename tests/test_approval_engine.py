import pytest

from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import ApprovalRequest, Feature
from sdlc_platform.services import approvals
from sdlc_platform.services.errors import ConflictError, ValidationFailedError


def _feature(session) -> Feature:
    feature = Feature(key="FEAT-0001", title="SIP pause", description="x" * 30, created_by="pm1", status="in_progress")
    session.add(feature)
    session.flush()
    return feature


def _artifact_with_version():
    with session_scope() as session:
        feature = _feature(session)
        artifact = approvals.ensure_artifact(session, feature.id, "prd", "prd_document")
        version = approvals.add_version(session, artifact, {"title": "v1"}, source="generated", created_by="ai")
        return artifact.id, version.id


def _pending(artifact_id):
    with session_scope() as session:
        return approvals.pending_approval(session, artifact_id).id


def test_new_version_supersedes_pending_and_keeps_one_pending():
    artifact_id, v1 = _artifact_with_version()
    with session_scope() as session:
        v2 = approvals.edit_version(session, artifact_id, base_version_id=v1, content={"title": "v2"}, actor="pm1")
        assert v2.version_number == 2 and v2.previous_version_id == v1
    with session_scope() as session:
        statuses = sorted(a.status for a in session.query(ApprovalRequest).filter_by(artifact_id=artifact_id))
        assert statuses == ["pending", "superseded"]


def test_stale_edit_is_rejected_optimistic_concurrency():
    artifact_id, v1 = _artifact_with_version()
    with session_scope() as session:
        approvals.edit_version(session, artifact_id, base_version_id=v1, content={"title": "v2"}, actor="pm1")
    with pytest.raises(ConflictError):
        with session_scope() as session:
            approvals.edit_version(session, artifact_id, base_version_id=v1, content={"title": "other"}, actor="pm2")


def test_noop_edit_creates_no_version():
    artifact_id, v1 = _artifact_with_version()
    with session_scope() as session:
        assert approvals.edit_version(session, artifact_id, base_version_id=v1, content={"title": "v1"}, actor="pm1").id == v1


def test_approval_binds_to_version_and_is_idempotent():
    artifact_id, v1 = _artifact_with_version()
    approval_id = _pending(artifact_id)
    with session_scope() as session:
        result = approvals.decide(session, approval_id, decision="approved", actor="pm1", expected_version_id=v1)
        assert result.artifact.approved_version_id == v1
    with session_scope() as session:  # same decision repeated -> idempotent
        assert approvals.decide(session, approval_id, decision="approved", actor="pm1", expected_version_id=v1).repeated
    with pytest.raises(ConflictError):  # different decision on decided request -> conflict
        with session_scope() as session:
            approvals.decide(session, approval_id, decision="rejected", actor="pm1", expected_version_id=v1, feedback="no")


def test_decision_on_outdated_version_is_refused():
    artifact_id, v1 = _artifact_with_version()
    old_approval = _pending(artifact_id)
    with session_scope() as session:
        approvals.edit_version(session, artifact_id, base_version_id=v1, content={"title": "v2"}, actor="pm1")
    with pytest.raises(ConflictError):
        with session_scope() as session:
            approvals.decide(session, old_approval, decision="approved", actor="pm1", expected_version_id=v1)


def test_editing_approved_artifact_invalidates_approval():
    artifact_id, v1 = _artifact_with_version()
    with session_scope() as session:
        approvals.decide(session, _pending(artifact_id), decision="approved", actor="pm1", expected_version_id=v1)
    with session_scope() as session:
        v2 = approvals.edit_version(session, artifact_id, base_version_id=v1, content={"title": "edited"}, actor="pm1")
        artifact = approvals.require_artifact(session, artifact_id)
        assert artifact.approved_version_id is None and artifact.status == "submitted"
        assert approvals.pending_approval(session, artifact_id).artifact_version_id == v2.id


def test_feedback_required_for_changes_and_rejection():
    artifact_id, v1 = _artifact_with_version()
    with pytest.raises(ValidationFailedError):
        with session_scope() as session:
            approvals.decide(session, _pending(artifact_id), decision="changes_requested", actor="pm1", expected_version_id=v1)


def test_manual_edit_summary_and_revision_feedback():
    artifact_id, v1 = _artifact_with_version()
    with session_scope() as session:
        v2 = approvals.edit_version(session, artifact_id, base_version_id=v1, content={"title": "v1", "scope": ["a"]}, actor="pm1")
        approvals.add_comment(session, artifact_id, author="pm1", body="Add cut-off rule", kind="change_request", anchor="business_rules")
        approvals.decide(session, approvals.pending_approval(session, artifact_id).id, decision="changes_requested",
                         actor="pm1", expected_version_id=v2.id, feedback="Mention mandate")
    with session_scope() as session:
        artifact = approvals.require_artifact(session, artifact_id)
        assert approvals.manual_edit_summary(session, artifact) == ["scope"]
        assert approvals.revision_feedback(session, artifact) == ["business_rules: Add cut-off rule", "Mention mandate"]
