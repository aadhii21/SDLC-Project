"""System-of-record schema for the platform.

Single source of truth rules:
- Artifact content, versions, approvals and external references live HERE.
- LangGraph checkpoints hold only routing state + ids, never artifact content,
  so the UI and the workflow can never disagree about what was approved.
"""
import uuid
from datetime import datetime, timezone, UTC
from typing import Optional

from sqlalchemy import (
    JSON,
    Computed,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from sdlc_platform.db.base import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


# --- Applications & features --------------------------------------------------

class Application(TimestampMixin, Base):
    __tablename__ = "applications"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    # e.g. {"repositories": ["fi-web"], "figma_file_keys": ["..."], "platforms": ["web","android","ios"]}
    config: Mapped[dict] = mapped_column(JSONType, default=dict)


class Feature(TimestampMixin, Base):
    __tablename__ = "features"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # Human-friendly stable id, e.g. FEAT-0007.
    key: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    application_id: Mapped[Optional[str]] = mapped_column(ForeignKey("applications.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    business_context: Mapped[str] = mapped_column(Text, default="")
    reference_links: Mapped[list] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    current_stage: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)

    application = relationship("Application")
    attachments = relationship("FeatureAttachment", back_populates="feature", order_by="FeatureAttachment.created_at")


class FeatureAttachment(Base):
    __tablename__ = "feature_attachments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    # Content-addressed storage: identical uploads share one file on disk.
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_path: Mapped[str] = mapped_column(String(500))
    extracted_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    redactions: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    feature = relationship("Feature", back_populates="attachments")


class FeatureRelationship(Base):
    __tablename__ = "feature_relationships"
    __table_args__ = (UniqueConstraint("feature_id", "related_feature_id", "relation_type"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    related_feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"))
    relation_type: Mapped[str] = mapped_column(String(32), default="similar")  # similar | depends_on | supersedes
    score: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(32), default="retrieval")  # retrieval | manual
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --- Workflow ------------------------------------------------------------------

class WorkflowRun(TimestampMixin, Base):
    __tablename__ = "workflow_runs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    # LangGraph checkpoint thread id -- one per run.
    thread_id: Mapped[str] = mapped_column(String(64), unique=True)
    # Independent lane of the workflow (see workflow/registry.py): "main" (PRD -> Jira),
    # "design_web", "design_mobile". At most one active run per feature x lane.
    lane: Mapped[str] = mapped_column(String(32), default="main", server_default="main", index=True)
    # Idempotency key of the node execution that started this run (lane hand-off),
    # so re-executing that node after a crash never starts the lane twice.
    triggered_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    # running | waiting | completed | failed | superseded
    status: Mapped[str] = mapped_column(String(32), default="running", index=True)
    start_stage: Mapped[str] = mapped_column(String(32))
    current_stage: Mapped[Optional[str]] = mapped_column(String(32))
    # What the graph is paused on, e.g. {"kind": "approval", "stage": "prd", "approval_id": "..."}
    waiting_on: Mapped[Optional[dict]] = mapped_column(JSONType, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class StageState(TimestampMixin, Base):
    __tablename__ = "workflow_stage_states"
    __table_args__ = (UniqueConstraint("feature_id", "stage"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(32))
    # pending | generating | awaiting_review | revision_in_progress | approved |
    # rejected | executing | waiting_external | failed | completed | blocked
    status: Mapped[str] = mapped_column(String(32), default="pending")
    run_id: Mapped[Optional[str]] = mapped_column(ForeignKey("workflow_runs.id"), nullable=True)
    detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)


# --- Artifacts, versions, approvals --------------------------------------------

class Artifact(TimestampMixin, Base):
    __tablename__ = "artifacts"
    __table_args__ = (UniqueConstraint("feature_id", "stage"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(32))  # prd | jira | design_web | design_mobile | ...
    kind: Mapped[str] = mapped_column(String(32))   # prd_document | jira_plan | design_spec
    title: Mapped[str] = mapped_column(String(300), default="")
    # Latest generated version.
    current_version_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    # Latest approved version. For stages with retain_approval (designs) this can
    # be older than current_version_id while a newer revision awaits review.
    approved_version_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    # draft | submitted | approved | changes_requested | rejected | revision_in_progress
    status: Mapped[str] = mapped_column(String(32), default="draft")

    versions = relationship("ArtifactVersion", back_populates="artifact", order_by="ArtifactVersion.version_number")


class ArtifactVersion(Base):
    __tablename__ = "artifact_versions"
    __table_args__ = (UniqueConstraint("artifact_id", "version_number"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    previous_version_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    content: Mapped[dict] = mapped_column(JSONType)
    # generated | manual_edit | revision | regenerated
    source: Mapped[str] = mapped_column(String(32))
    # draft | submitted | approved | changes_requested | rejected | superseded
    status: Mapped[str] = mapped_column(String(32), default="submitted")
    created_by: Mapped[str] = mapped_column(String(120))
    change_summary: Mapped[str] = mapped_column(Text, default="")
    # Knowledge used to generate this version (doc ids, similar features) -- traceability.
    generation_context: Mapped[dict] = mapped_column(JSONType, default=dict)
    # Automated evaluator verdict, if one ran.
    evaluation: Mapped[Optional[dict]] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    artifact = relationship("Artifact", back_populates="versions")


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(32))
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id", ondelete="CASCADE"))
    artifact_version_id: Mapped[str] = mapped_column(ForeignKey("artifact_versions.id", ondelete="CASCADE"))
    revision_number: Mapped[int] = mapped_column(Integer, default=1)
    # pending | approved | changes_requested | rejected | superseded
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    decision: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    decided_by: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    feedback: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    external_reference: Mapped[Optional[dict]] = mapped_column(JSONType, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


Index(
    "uq_one_pending_approval_per_artifact",
    ApprovalRequest.artifact_id,
    unique=True,
    postgresql_where=(ApprovalRequest.status == "pending"),
    sqlite_where=(ApprovalRequest.status == "pending"),
)


class ReviewComment(Base):
    __tablename__ = "review_comments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id", ondelete="CASCADE"), index=True)
    artifact_version_id: Mapped[str] = mapped_column(ForeignKey("artifact_versions.id", ondelete="CASCADE"))
    author: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(Text)
    # comment | change_request | decision
    kind: Mapped[str] = mapped_column(String(32), default="comment")
    # Optional anchor, e.g. "business_rules[2]" or "screen:Pause SIP".
    anchor: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    # Set when an approver explicitly promotes this into reusable knowledge.
    promoted_document_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --- External references ----------------------------------------------------------

class JiraIssue(TimestampMixin, Base):
    __tablename__ = "jira_issues"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    artifact_version_id: Mapped[str] = mapped_column(ForeignKey("artifact_versions.id"))
    # Stable key of the plan item ("epic" or the task's item_key) -- survives edits.
    plan_item_key: Mapped[str] = mapped_column(String(64))
    # feature_id + plan_item_key: the duplicate-prevention key; also written to
    # Jira as a label so a lost DB write can be recovered by JQL lookup.
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    issue_type: Mapped[str] = mapped_column(String(32))
    summary: Mapped[str] = mapped_column(String(500))
    issue_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    issue_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    parent_issue_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # pending | created | failed
    status: Mapped[str] = mapped_column(String(32), default="pending")
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)


class FigmaReference(TimestampMixin, Base):
    __tablename__ = "figma_references"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    artifact_version_id: Mapped[str] = mapped_column(ForeignKey("artifact_versions.id"), unique=True)
    # web | mobile (the design stage this version belongs to)
    design_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True, index=True)
    # pending | rendering | completed | failed | not_configured
    status: Mapped[str] = mapped_column(String(32), default="pending")
    file_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    # Link to the Figma file (all features, types and versions share it).
    file_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    # Link that opens this version's own page directly.
    page_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    page_name: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    page_node_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # [{"screen": "...", "breakpoint": "mobile", "node_id": "12:34"}]
    frames: Mapped[list] = mapped_column(JSONType, default=list)
    # True only once Figma MCP get_metadata confirmed the page exists in the file.
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    screens: Mapped[list] = mapped_column(JSONType, default=list)
    warnings: Mapped[list] = mapped_column(JSONType, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class RepositoryLink(TimestampMixin, Base):
    __tablename__ = "repository_links"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    repository: Mapped[str] = mapped_column(String(200))
    branch: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    pull_request_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    pull_request_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    jira_issue_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120))


# --- Knowledge -----------------------------------------------------------------------

class KnowledgeSource(TimestampMixin, Base):
    __tablename__ = "knowledge_sources"
    __table_args__ = (UniqueConstraint("domain", "uri"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # application | feature_history
    domain: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(300))
    source_type: Mapped[str] = mapped_column(String(32))  # file | upload | artifact | figma | repository | manual
    uri: Mapped[str] = mapped_column(String(800))
    version: Mapped[str] = mapped_column(String(64), default="1")


class KnowledgeDocument(TimestampMixin, Base):
    __tablename__ = "knowledge_documents"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    source_id: Mapped[Optional[str]] = mapped_column(ForeignKey("knowledge_sources.id"), nullable=True)
    domain: Mapped[str] = mapped_column(String(32), index=True)
    # application: architecture | module | business_rule | regulatory | api | database |
    #   workflow | design_system | standard | qa | general
    # feature_history: feature_request | prd | jira_plan | design | feedback | decision | correction
    category: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    # active | superseded | rejected | draft | archived
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    # True = approved/confirmed (may be cited as fact). False = historical record only.
    authoritative: Mapped[bool] = mapped_column(Boolean, default=False)
    effective_from: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    effective_to: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    source_version: Mapped[str] = mapped_column(String(64), default="1")
    feature_id: Mapped[Optional[str]] = mapped_column(ForeignKey("features.id", ondelete="SET NULL"), nullable=True)
    artifact_version_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    tags: Mapped[list] = mapped_column(JSONType, default=list)
    metadata_: Mapped[dict] = mapped_column("metadata", JSONType, default=dict)
    redactions: Mapped[int] = mapped_column(Integer, default=0)
    # Set once the vector index (Qdrant) holds this document.
    indexed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="system")
    # Maintained by PostgreSQL; GIN-indexed so keyword retrieval is an index lookup.
    search_vector = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', coalesce(title, '') || ' ' || coalesce(content, ''))", persisted=True),
        nullable=True, deferred=True,
    )

    __table_args__ = (Index("ix_knowledge_documents_search_vector", "search_vector", postgresql_using="gin"),)


# --- Observability ----------------------------------------------------------------------

class ExecutionLog(Base):
    __tablename__ = "execution_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    feature_id: Mapped[str] = mapped_column(ForeignKey("features.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    stage: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    level: Mapped[str] = mapped_column(String(16), default="info")
    event: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(120), default="system")
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
