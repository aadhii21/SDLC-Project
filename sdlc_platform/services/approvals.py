"""The reusable approval & revision engine.

One mechanism for every stage (PRD, Jira, design -- later tests, code review).
Invariants enforced here, not in callers:
  * every content change creates a new immutable ArtifactVersion;
  * an approval decision applies to exactly one version, and only if that
    version is still the artifact's current version (optimistic concurrency);
  * a new version supersedes any pending approval and clears a previous
    approval (editing an approved artifact requires re-approval) -- unless the
    stage retains approvals (designs): then the latest approved version stays
    the approved reference until a reviewer approves a newer one;
  * version numbers are assigned under a row lock on the artifact, so
    concurrent requests can never produce the same number;
  * one pending approval per artifact (partial unique index);
  * repeating the same decision is idempotent; a different decision on an
    already-decided request is a conflict.
"""
from dataclasses import dataclass
from typing import Callable, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sdlc_platform.db.models import ApprovalRequest, Artifact, ArtifactVersion, ReviewComment, utcnow
from sdlc_platform.services.errors import ConflictError, NotFoundError, ValidationFailedError

DECISIONS = {"approved", "changes_requested", "rejected", "regenerate"}
# What each decision does to the version/artifact status.
_VERSION_STATUS = {"approved": "approved", "changes_requested": "changes_requested",
                   "rejected": "rejected", "regenerate": "changes_requested"}


@dataclass
class DecisionResult:
    approval: ApprovalRequest
    version: ArtifactVersion
    artifact: Artifact
    repeated: bool = False


def get_artifact(session: Session, feature_id: str, stage: str) -> Optional[Artifact]:
    return session.scalar(select(Artifact).where(Artifact.feature_id == feature_id, Artifact.stage == stage))


def require_artifact(session: Session, artifact_id: str, *, lock: bool = False) -> Artifact:
    query = select(Artifact).where(Artifact.id == artifact_id)
    if lock:
        query = query.with_for_update()
    artifact = session.scalar(query)
    if artifact is None:
        raise NotFoundError(f"artifact {artifact_id} not found")
    return artifact


def current_version(session: Session, artifact: Artifact) -> Optional[ArtifactVersion]:
    return session.get(ArtifactVersion, artifact.current_version_id) if artifact.current_version_id else None


def pending_approval(session: Session, artifact_id: str) -> Optional[ApprovalRequest]:
    return session.scalar(select(ApprovalRequest).where(
        ApprovalRequest.artifact_id == artifact_id, ApprovalRequest.status == "pending"))


def decided_for_current(session: Session, artifact: Optional[Artifact]) -> Optional[ApprovalRequest]:
    """The decision on the artifact's CURRENT version, if one was made."""
    latest = latest_approval(session, artifact.id) if artifact else None
    if latest is None or latest.status in ("pending", "superseded") or latest.artifact_version_id != artifact.current_version_id:
        return None
    return latest


def latest_approval(session: Session, artifact_id: str) -> Optional[ApprovalRequest]:
    return session.scalar(select(ApprovalRequest).where(ApprovalRequest.artifact_id == artifact_id)
                          .order_by(ApprovalRequest.requested_at.desc(), ApprovalRequest.revision_number.desc()).limit(1))


def ensure_artifact(session: Session, feature_id: str, stage: str, kind: str, title: str = "") -> Artifact:
    artifact = get_artifact(session, feature_id, stage)
    if artifact is None:
        artifact = Artifact(feature_id=feature_id, stage=stage, kind=kind, title=title, status="draft")
        session.add(artifact)
        session.flush()
    return artifact


def add_version(
    session: Session,
    artifact: Artifact,
    content: dict,
    *,
    source: str,
    created_by: str,
    change_summary: str = "",
    generation_context: Optional[dict] = None,
    evaluation: Optional[dict] = None,
    submit: bool = True,
    retain_approval: bool = False,
) -> ArtifactVersion:
    """Append an immutable version; supersede pending review; open a new one."""
    session.execute(select(Artifact.id).where(Artifact.id == artifact.id).with_for_update())  # serialise numbering
    next_number = (session.scalar(select(func.max(ArtifactVersion.version_number))
                                  .where(ArtifactVersion.artifact_id == artifact.id)) or 0) + 1
    previous = current_version(session, artifact)

    for pending in session.scalars(select(ApprovalRequest).where(
            ApprovalRequest.artifact_id == artifact.id, ApprovalRequest.status == "pending")):
        pending.status = "superseded"
        pending.decided_at = utcnow()
    superseded_statuses = ("submitted", "draft", "changes_requested") + (() if retain_approval else ("approved",))
    if previous is not None and previous.status in superseded_statuses:
        previous.status = "superseded"
    session.flush()  # the partial unique index must see the superseded row first

    version = ArtifactVersion(
        artifact_id=artifact.id, version_number=next_number,
        previous_version_id=previous.id if previous else None, content=content, source=source,
        status="submitted" if submit else "draft", created_by=created_by, change_summary=change_summary,
        generation_context=generation_context or {}, evaluation=evaluation,
    )
    session.add(version)
    session.flush()

    artifact.current_version_id = version.id
    if not retain_approval:
        artifact.approved_version_id = None  # any change invalidates a previous approval
    artifact.status = "submitted" if submit else "draft"
    if content.get("title"):
        artifact.title = str(content["title"])[:300]
    elif content.get("feature_name"):
        artifact.title = str(content["feature_name"])[:300]
    elif isinstance(content.get("epic"), dict):
        artifact.title = str(content["epic"].get("title", ""))[:300]

    if submit:
        session.add(ApprovalRequest(
            feature_id=artifact.feature_id, stage=artifact.stage, artifact_id=artifact.id,
            artifact_version_id=version.id, revision_number=next_number, status="pending",
        ))
        session.flush()
    return version


def edit_version(
    session: Session,
    artifact_id: str,
    *,
    base_version_id: str,
    content: dict,
    actor: str,
    change_summary: str = "",
    validator: Optional[Callable[[dict], dict]] = None,
    retain_approval: bool = False,
) -> ArtifactVersion:
    """Manual edit. `base_version_id` is the version the editor started from;
    if someone else changed the artifact meanwhile, the edit is refused
    instead of silently overwriting their change."""
    artifact = require_artifact(session, artifact_id, lock=True)
    if artifact.current_version_id != base_version_id:
        raise ConflictError("artifact changed since you opened it -- reload to see the latest version")
    if artifact.status == "revision_in_progress":
        raise ConflictError("a regeneration is in progress for this artifact -- wait for it to finish")
    normalized = validator(content) if validator else content
    current = current_version(session, artifact)
    if current is not None and current.content == normalized:
        return current  # no-op edit: no new version, approval state untouched
    return add_version(session, artifact, normalized, source="manual_edit", created_by=actor,
                       change_summary=change_summary or "Manual edit", retain_approval=retain_approval)


def decide(
    session: Session,
    approval_id: str,
    *,
    decision: str,
    actor: str,
    expected_version_id: str,
    feedback: str = "",
    precondition: Optional[Callable[[ArtifactVersion], Optional[str]]] = None,
) -> DecisionResult:
    if decision not in DECISIONS:
        raise ValidationFailedError(f"decision must be one of {sorted(DECISIONS)}")
    if decision in ("changes_requested", "rejected") and not feedback.strip():
        raise ValidationFailedError("feedback is required when requesting changes or rejecting")

    approval = session.scalar(select(ApprovalRequest).where(ApprovalRequest.id == approval_id).with_for_update())
    if approval is None:
        raise NotFoundError(f"approval {approval_id} not found")
    artifact = require_artifact(session, approval.artifact_id, lock=True)
    version = session.get(ArtifactVersion, approval.artifact_version_id)

    if approval.status != "pending":
        if approval.decision == decision and approval.decided_by == actor:
            return DecisionResult(approval, version, artifact, repeated=True)  # idempotent retry
        raise ConflictError(f"approval already {approval.status}" + (f" by {approval.decided_by}" if approval.decided_by else ""))
    if approval.artifact_version_id != expected_version_id or artifact.current_version_id != expected_version_id:
        raise ConflictError("this approval is for a different version than the one you reviewed -- reload")
    if decision == "approved" and precondition is not None:
        problem = precondition(version)
        if problem:
            raise ConflictError(problem)

    now = utcnow()
    approval.status = "changes_requested" if decision == "regenerate" else decision
    approval.decision = decision
    approval.decided_by = actor
    approval.decided_at = now
    approval.feedback = feedback or None
    version.status = _VERSION_STATUS[decision]
    artifact.status = _VERSION_STATUS[decision]
    if decision == "approved":
        artifact.approved_version_id = version.id
    if feedback.strip():
        session.add(ReviewComment(
            feature_id=artifact.feature_id, artifact_id=artifact.id, artifact_version_id=version.id,
            author=actor, body=feedback.strip(), kind="decision",
        ))
    session.flush()
    return DecisionResult(approval, version, artifact)


def add_comment(session: Session, artifact_id: str, *, author: str, body: str, kind: str = "comment",
                anchor: Optional[str] = None, version_id: Optional[str] = None) -> ReviewComment:
    if not body.strip():
        raise ValidationFailedError("comment body is empty")
    if kind not in ("comment", "change_request"):
        raise ValidationFailedError("kind must be comment or change_request")
    artifact = require_artifact(session, artifact_id)
    target_version = version_id or artifact.current_version_id
    if target_version is None:
        raise ConflictError("artifact has no version to comment on yet")
    comment = ReviewComment(feature_id=artifact.feature_id, artifact_id=artifact.id, artifact_version_id=target_version,
                            author=author, body=body.strip()[:8000], kind=kind, anchor=anchor)
    session.add(comment)
    session.flush()
    return comment


def revision_feedback(session: Session, artifact: Artifact) -> list[str]:
    """Feedback a revision must address: the decision feedback plus any
    change-request comments made on the version under review."""
    version_id = artifact.current_version_id
    comments = session.scalars(select(ReviewComment).where(
        ReviewComment.artifact_version_id == version_id,
        ReviewComment.kind.in_(("decision", "change_request")),
    ).order_by(ReviewComment.created_at)).all()
    return [f"{c.anchor}: {c.body}" if c.anchor else c.body for c in comments]


def manual_edit_summary(session: Session, artifact: Artifact) -> list[str]:
    """Top-level fields the reviewer changed by hand since the last
    machine-generated version -- these must survive regeneration."""
    versions = session.scalars(select(ArtifactVersion).where(ArtifactVersion.artifact_id == artifact.id)
                               .order_by(ArtifactVersion.version_number.desc())).all()
    if not versions or versions[0].source != "manual_edit":
        return []
    base = next((v for v in versions[1:] if v.source != "manual_edit"), None)
    if base is None:
        return []
    current = versions[0].content
    return sorted(k for k in set(current) | set(base.content) if current.get(k) != base.content.get(k))
