"""Feature-history learning: what gets recorded, and with which authority.

  feature submitted            -> feature_request   (non-authoritative; a request, not a decision)
  artifact version approved    -> prd/jira_plan/design (AUTHORITATIVE)
  artifact version rejected    -> same category, status "rejected" (historical only)
  changes requested / comments -> feedback          (non-authoritative)
  explicit promotion           -> business_rule / decision / correction (AUTHORITATIVE) -- knowledge.promote_comment
"""
import json

from sqlalchemy.orm import Session

from sdlc_platform.db.models import Artifact, ArtifactVersion, Feature
from sdlc_platform.services import knowledge

STAGE_CATEGORY = {"prd": "prd", "jira": "jira_plan", "design_web": "design", "design_mobile": "design"}


def record_feature_request(session: Session, feature: Feature) -> None:
    knowledge.upsert_document(
        session, domain="feature_history", category="feature_request", title=f"{feature.key}: {feature.title}",
        content=f"{feature.description}\n\nBusiness context: {feature.business_context or '-'}",
        source_uri=f"feature:{feature.id}:request", source_type="artifact", feature_id=feature.id,
        authoritative=False, actor=feature.created_by,
    )


def _render(content: dict) -> str:
    return json.dumps(content, ensure_ascii=False, indent=1)[:knowledge.MAX_CONTENT_CHARS]


def record_decision(session: Session, feature: Feature, artifact: Artifact, version: ArtifactVersion, decision: str,
                    feedback: str, actor: str) -> None:
    category = STAGE_CATEGORY.get(artifact.stage)
    if category is None:
        return
    if decision == "approved":
        knowledge.upsert_document(
            session, domain="feature_history", category=category,
            title=f"{feature.key} approved {artifact.stage} v{version.version_number}: {artifact.title}",
            content=_render(version.content), source_uri=f"feature:{feature.id}:{artifact.stage}:approved",
            source_type="artifact", source_version=str(version.version_number), authoritative=True,
            feature_id=feature.id, artifact_version_id=version.id, actor=actor,
        )
    elif decision == "rejected":
        knowledge.upsert_document(
            session, domain="feature_history", category=category, status="rejected",
            title=f"{feature.key} REJECTED {artifact.stage} v{version.version_number}: {artifact.title}",
            content=f"Rejection reason: {feedback}\n\n{_render(version.content)}",
            source_uri=f"feature:{feature.id}:{artifact.stage}:v{version.version_number}:rejected",
            source_type="artifact", authoritative=False, feature_id=feature.id, artifact_version_id=version.id,
            actor=actor, supersede_previous=False,
        )
    if feedback.strip():
        knowledge.upsert_document(
            session, domain="feature_history", category="feedback",
            title=f"{feature.key} {artifact.stage} feedback on v{version.version_number} ({decision})",
            content=f"Feature: {feature.title}\nFeedback: {feedback}",
            source_uri=f"feature:{feature.id}:{artifact.stage}:v{version.version_number}:feedback",
            source_type="artifact", authoritative=False, feature_id=feature.id, artifact_version_id=version.id,
            actor=actor, supersede_previous=False,
        )
