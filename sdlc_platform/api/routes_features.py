"""Features, artifacts, approvals, comments, logs, dashboard."""
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from sdlc_platform.api import serializers as ser
from sdlc_platform.api.deps import current_principal
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import ArtifactVersion, ExecutionLog, Feature
from sdlc_platform.services import approvals, features, knowledge, workflow_actions
from sdlc_platform.services.auth import Principal
from sdlc_platform.services.errors import NotFoundError
from sdlc_platform.workflow.registry import stage as get_stage

router = APIRouter(prefix="/api", tags=["features"])


class FeatureCreate(BaseModel):
    title: str = Field(min_length=5, max_length=300)
    description: str = Field(min_length=20, max_length=20000)
    business_context: str = Field(default="", max_length=20000)
    reference_links: List[str] = Field(default_factory=list, max_length=20)
    application_key: Optional[str] = None
    start: bool = True


class DecisionBody(BaseModel):
    decision: Literal["approved", "changes_requested", "rejected", "regenerate"]
    expected_version_id: str
    feedback: str = Field(default="", max_length=20000)
    target_screens: List[str] = Field(default_factory=list)
    allow_spec_only: bool = False


class EditBody(BaseModel):
    base_version_id: str
    content: dict
    change_summary: str = Field(default="", max_length=2000)


class CommentBody(BaseModel):
    body: str = Field(min_length=1, max_length=8000)
    kind: Literal["comment", "change_request"] = "comment"
    anchor: Optional[str] = Field(default=None, max_length=200)


class RegenerateBody(BaseModel):
    feedback: str = Field(default="", max_length=20000)
    target_screens: List[str] = Field(default_factory=list)


class PromoteBody(BaseModel):
    target: Literal["business_rule", "decision", "correction"]
    title: str = Field(min_length=3, max_length=300)
    content: Optional[str] = Field(default=None, max_length=20000)


def _feature(session, feature_id: str) -> Feature:
    feature = session.get(Feature, feature_id)
    if feature is None:
        raise NotFoundError(f"feature {feature_id} not found")
    return feature


@router.get("/me")
def me(principal: Principal = Depends(current_principal)) -> dict:
    return {"user_id": principal.user_id, "roles": sorted(principal.roles)}


@router.get("/dashboard")
def dashboard(principal: Principal = Depends(current_principal)) -> dict:
    with session_scope() as session:
        counts = dict(session.execute(select(Feature.status, func.count()).group_by(Feature.status)).all())
        recent = session.scalars(select(Feature).order_by(Feature.updated_at.desc()).limit(10)).all()
        logs = session.scalars(select(ExecutionLog).order_by(ExecutionLog.created_at.desc()).limit(20)).all()
        keys = {f.id: f.key for f in session.scalars(select(Feature).where(Feature.id.in_({entry.feature_id for entry in logs})))}
        return {
            "counts": {
                "total": sum(counts.values()),
                "in_progress": counts.get("in_progress", 0) + counts.get("draft", 0),
                "awaiting_approval": counts.get("awaiting_approval", 0),
                "approved": counts.get("completed", 0),
                "revision_requested": counts.get("revision_requested", 0),
                "rejected": counts.get("rejected", 0),
                "failed": counts.get("failed", 0),
            },
            "recent_features": [ser.feature_summary(f) for f in recent],
            "recent_activity": [{**ser.log_json(entry), "feature_key": keys.get(entry.feature_id)} for entry in logs],
        }


@router.get("/features")
def list_features(status: Optional[str] = None, q: Optional[str] = Query(default=None, max_length=200),
                  principal: Principal = Depends(current_principal)) -> List[dict]:
    with session_scope() as session:
        query = select(Feature).order_by(Feature.created_at.desc())
        if status:
            query = query.where(Feature.status == status)
        if q:
            like = f"%{q}%"
            query = query.where(or_(Feature.title.ilike(like), Feature.key.ilike(like)))
        return [ser.feature_summary(f) for f in session.scalars(query.limit(200))]


@router.post("/features", status_code=201)
async def create_feature(body: FeatureCreate, principal: Principal = Depends(current_principal)) -> dict:
    principal.require({"pm"}, "create features")
    with session_scope() as session:
        feature = features.create_feature(session, title=body.title, description=body.description,
                                          business_context=body.business_context, reference_links=body.reference_links,
                                          actor=principal.user_id, application_key=body.application_key)
        feature_id, key = feature.id, feature.key
    if body.start:
        await workflow_actions.start_workflow(feature_id, principal)
    return {"id": feature_id, "key": key}


@router.post("/features/{feature_id}/attachments", status_code=201)
async def upload_attachment(feature_id: str, file: UploadFile = File(...), principal: Principal = Depends(current_principal)) -> dict:
    principal.require({"pm"}, "attach documents")
    data = await file.read()
    with session_scope() as session:
        attachment = features.add_attachment(session, feature_id, filename=file.filename or "upload", data=data,
                                             content_type=file.content_type, actor=principal.user_id)
        return {"id": attachment.id, "filename": attachment.filename, "redactions": attachment.redactions}


@router.post("/features/{feature_id}/start")
async def start(feature_id: str, principal: Principal = Depends(current_principal)) -> dict:
    return {"run_id": await workflow_actions.start_workflow(feature_id, principal)}


@router.get("/features/{feature_id}")
def get_feature(feature_id: str, principal: Principal = Depends(current_principal)) -> dict:
    with session_scope() as session:
        return ser.feature_detail(session, _feature(session, feature_id), principal)


@router.get("/features/{feature_id}/artifacts/{stage}")
def get_artifact(feature_id: str, stage: str, principal: Principal = Depends(current_principal)) -> dict:
    get_stage(stage)
    with session_scope() as session:
        _feature(session, feature_id)
        artifact = approvals.get_artifact(session, feature_id, stage)
        if artifact is None:
            raise NotFoundError(f"{stage} has not been generated yet")
        return ser.artifact_detail(session, artifact)


@router.get("/artifacts/{artifact_id}/versions/{version_id}")
def get_version(artifact_id: str, version_id: str, principal: Principal = Depends(current_principal)) -> dict:
    with session_scope() as session:
        version = session.get(ArtifactVersion, version_id)
        if version is None or version.artifact_id != artifact_id:
            raise NotFoundError("version not found")
        return ser.version_full(version)


@router.put("/artifacts/{artifact_id}")
async def edit_artifact(artifact_id: str, body: EditBody, principal: Principal = Depends(current_principal)) -> dict:
    return await workflow_actions.edit_artifact(artifact_id, base_version_id=body.base_version_id, content=body.content,
                                                change_summary=body.change_summary, principal=principal)


@router.post("/artifacts/{artifact_id}/comments", status_code=201)
def add_comment(artifact_id: str, body: CommentBody, principal: Principal = Depends(current_principal)) -> dict:
    with session_scope() as session:
        comment = approvals.add_comment(session, artifact_id, author=principal.user_id, body=body.body, kind=body.kind,
                                        anchor=body.anchor)
        return ser.comment_json(comment)


@router.post("/comments/{comment_id}/promote", status_code=201)
def promote_comment(comment_id: str, body: PromoteBody, principal: Principal = Depends(current_principal)) -> dict:
    principal.require({"pm", "tech_lead", "designer"}, "promote feedback into knowledge")
    with session_scope() as session:
        doc = knowledge.promote_comment(session, comment_id, actor=principal.user_id, target=body.target, title=body.title,
                                        content=body.content)
        return ser.knowledge_json(doc)


@router.post("/approvals/{approval_id}/decision")
async def decide(approval_id: str, body: DecisionBody, principal: Principal = Depends(current_principal)) -> dict:
    return await workflow_actions.decide(approval_id, decision=body.decision, feedback=body.feedback,
                                         expected_version_id=body.expected_version_id, principal=principal,
                                         target_screens=body.target_screens, allow_spec_only=body.allow_spec_only)


@router.post("/features/{feature_id}/stages/{stage}/regenerate")
async def regenerate(feature_id: str, stage: str, body: RegenerateBody, principal: Principal = Depends(current_principal)) -> dict:
    get_stage(stage)
    return await workflow_actions.regenerate(feature_id, stage, feedback=body.feedback, principal=principal,
                                             target_screens=body.target_screens)


@router.post("/features/{feature_id}/stages/{stage}/retry")
async def retry(feature_id: str, stage: str, principal: Principal = Depends(current_principal)) -> dict:
    return {"run_id": await workflow_actions.retry(feature_id, stage, principal)}


@router.get("/features/{feature_id}/logs")
def logs(feature_id: str, limit: int = Query(default=200, le=1000), principal: Principal = Depends(current_principal)) -> List[dict]:
    with session_scope() as session:
        return [ser.log_json(entry) for entry in session.scalars(
            select(ExecutionLog).where(ExecutionLog.feature_id == feature_id).order_by(ExecutionLog.created_at.desc()).limit(limit))]
