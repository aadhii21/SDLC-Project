"""DB rows -> JSON. Every status shown in the UI comes from here, i.e. from
persisted state -- the frontend never derives workflow state itself."""
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from sdlc_platform.db.models import (
    ApprovalRequest,
    Artifact,
    ArtifactVersion,
    ExecutionLog,
    Feature,
    FeatureRelationship,
    FigmaReference,
    JiraIssue,
    KnowledgeDocument,
    RepositoryLink,
    ReviewComment,
    StageState,
    WorkflowRun,
)
from sdlc_platform.services import approvals
from sdlc_platform.services.auth import Principal
from sdlc_platform.workflow.registry import STAGES


def _ts(value) -> Optional[str]:
    return value.isoformat() if value else None


def feature_summary(f: Feature) -> dict:
    return {"id": f.id, "key": f.key, "title": f.title, "status": f.status, "current_stage": f.current_stage,
            "created_by": f.created_by, "created_at": _ts(f.created_at), "updated_at": _ts(f.updated_at)}


def version_meta(v: ArtifactVersion) -> dict:
    return {"id": v.id, "version_number": v.version_number, "previous_version_id": v.previous_version_id,
            "source": v.source, "status": v.status, "created_by": v.created_by, "change_summary": v.change_summary,
            "created_at": _ts(v.created_at)}


def version_full(v: ArtifactVersion) -> dict:
    return {**version_meta(v), "content": v.content, "generation_context": v.generation_context, "evaluation": v.evaluation}


def approval_json(a: ApprovalRequest) -> dict:
    return {"id": a.id, "stage": a.stage, "artifact_version_id": a.artifact_version_id, "revision_number": a.revision_number,
            "status": a.status, "decision": a.decision, "decided_by": a.decided_by, "feedback": a.feedback,
            "external_reference": a.external_reference, "requested_at": _ts(a.requested_at), "decided_at": _ts(a.decided_at)}


def comment_json(c: ReviewComment) -> dict:
    return {"id": c.id, "artifact_version_id": c.artifact_version_id, "author": c.author, "body": c.body, "kind": c.kind,
            "anchor": c.anchor, "promoted_document_id": c.promoted_document_id, "created_at": _ts(c.created_at)}


def artifact_brief(session: Session, a: Optional[Artifact]) -> Optional[dict]:
    if a is None:
        return None
    current = approvals.current_version(session, a)
    pending = approvals.pending_approval(session, a.id)
    return {"id": a.id, "stage": a.stage, "kind": a.kind, "title": a.title, "status": a.status,
            "current_version_id": a.current_version_id, "approved_version_id": a.approved_version_id,
            "current_version_number": current.version_number if current else None,
            "pending_approval": approval_json(pending) if pending else None}


def feature_detail(session: Session, f: Feature, principal: Principal) -> dict:
    states = {s.stage: s for s in session.scalars(select(StageState).where(StageState.feature_id == f.id))}
    latest_runs = {}  # latest run per lane
    for run in session.scalars(select(WorkflowRun).where(WorkflowRun.feature_id == f.id).order_by(WorkflowRun.created_at.desc())):
        latest_runs.setdefault(run.lane, run)
    run = max(latest_runs.values(), key=lambda r: r.updated_at, default=None)
    stages = []
    for definition in STAGES:
        state = states.get(definition.key)
        stages.append({
            "key": definition.key, "title": definition.title,
            "status": state.status if state else "pending", "detail": state.detail if state else None, "lane": definition.lane,
            "attempts": state.attempts if state else 0, "updated_at": _ts(state.updated_at) if state else None,
            "reviewer_roles": sorted(definition.reviewer_roles), "can_review": principal.has_any(definition.reviewer_roles),
            "artifact": artifact_brief(session, approvals.get_artifact(session, f.id, definition.key)),
        })
    related = session.execute(select(FeatureRelationship, Feature).join(Feature, Feature.id == FeatureRelationship.related_feature_id)
                              .where(FeatureRelationship.feature_id == f.id).order_by(FeatureRelationship.score.desc())).all()
    return {
        "feature": {**feature_summary(f), "description": f.description, "business_context": f.business_context,
                    "reference_links": f.reference_links},
        "stages": stages,
        "run": run_json(run) if run else None,  # most recently active lane
        "runs": [run_json(r) for r in latest_runs.values()],
        "attachments": [{"id": a.id, "filename": a.filename, "size_bytes": a.size_bytes, "content_type": a.content_type,
                         "redactions": a.redactions, "has_text": bool(a.extracted_text), "created_at": _ts(a.created_at)}
                        for a in f.attachments],
        "jira_issues": [jira_json(i) for i in session.scalars(select(JiraIssue).where(JiraIssue.feature_id == f.id)
                                                               .order_by(JiraIssue.created_at))],
        "figma_references": [figma_json(r) for r in session.scalars(select(FigmaReference).where(FigmaReference.feature_id == f.id)
                                                                     .order_by(FigmaReference.created_at.desc()))],
        "repository_links": [repo_link_json(r) for r in session.scalars(select(RepositoryLink).where(RepositoryLink.feature_id == f.id))],
        "related_features": [{"feature_id": other.id, "key": other.key, "title": other.title, "status": other.status,
                              "relation": rel.relation_type, "score": round(rel.score, 3)} for rel, other in related],
    }


def run_json(run: WorkflowRun) -> dict:
    return {"id": run.id, "lane": run.lane, "status": run.status, "waiting_on": run.waiting_on, "error": run.error,
            "current_stage": run.current_stage, "updated_at": _ts(run.updated_at)}


def jira_json(i: JiraIssue) -> dict:
    return {"id": i.id, "plan_item_key": i.plan_item_key, "issue_type": i.issue_type, "summary": i.summary,
            "issue_key": i.issue_key, "issue_url": i.issue_url, "parent_issue_key": i.parent_issue_key,
            "status": i.status, "error": i.error, "attempts": i.attempts, "artifact_version_id": i.artifact_version_id}


def figma_json(r: FigmaReference) -> dict:
    return {"id": r.id, "artifact_version_id": r.artifact_version_id, "design_type": r.design_type, "status": r.status,
            "file_key": r.file_key, "file_url": r.file_url, "page_url": r.page_url, "page_name": r.page_name,
            "page_node_id": r.page_node_id, "frames": r.frames, "screens": r.screens,
            "verified": r.verified, "warnings": r.warnings, "notes": r.notes, "error": r.error,
            "created_at": _ts(r.created_at), "updated_at": _ts(r.updated_at)}


def repo_link_json(r: RepositoryLink) -> dict:
    return {"id": r.id, "provider": r.provider, "repository": r.repository, "branch": r.branch,
            "pull_request_id": r.pull_request_id, "pull_request_url": r.pull_request_url,
            "jira_issue_key": r.jira_issue_key, "created_by": r.created_by, "created_at": _ts(r.created_at)}


def artifact_detail(session: Session, a: Artifact) -> dict:
    versions = session.scalars(select(ArtifactVersion).where(ArtifactVersion.artifact_id == a.id)
                               .order_by(ArtifactVersion.version_number.desc())).all()
    current = next((v for v in versions if v.id == a.current_version_id), None)
    return {
        "artifact": artifact_brief(session, a),
        "current": version_full(current) if current else None,
        "versions": [version_meta(v) for v in versions],
        "approvals": [approval_json(x) for x in session.scalars(select(ApprovalRequest).where(ApprovalRequest.artifact_id == a.id)
                                                                .order_by(ApprovalRequest.requested_at.desc()))],
        "comments": [comment_json(c) for c in session.scalars(select(ReviewComment).where(ReviewComment.artifact_id == a.id)
                                                              .order_by(ReviewComment.created_at))],
    }


def log_json(entry: ExecutionLog) -> dict:
    return {"id": entry.id, "feature_id": entry.feature_id, "run_id": entry.run_id, "stage": entry.stage, "level": entry.level,
            "event": entry.event, "message": entry.message, "actor": entry.actor, "data": entry.data,
            "created_at": _ts(entry.created_at)}


def knowledge_json(d: KnowledgeDocument, full: bool = False) -> dict:
    data = {"id": d.id, "domain": d.domain, "category": d.category, "title": d.title, "status": d.status,
            "authoritative": d.authoritative, "effective_from": _ts(d.effective_from), "effective_to": _ts(d.effective_to),
            "superseded_by_id": d.superseded_by_id, "source_version": d.source_version, "feature_id": d.feature_id,
            "tags": d.tags, "redactions": d.redactions, "indexed": d.indexed_at is not None, "created_by": d.created_by,
            "created_at": _ts(d.created_at)}
    data["content" if full else "excerpt"] = d.content if full else d.content[:300]
    return data
