"""Helpers shared by stage implementations."""
import json
from typing import Optional

from sqlalchemy.orm import Session

from sdlc_platform.db.models import Artifact, ArtifactVersion, Feature
from sdlc_platform.services import approvals
from sdlc_platform.services.errors import ConflictError

ATTACHMENT_CHARS = 6000


def feature_brief(session: Session, feature: Feature) -> str:
    parts = [
        f"FEATURE {feature.key}: {feature.title}",
        f"DESCRIPTION:\n{feature.description}",
        f"BUSINESS CONTEXT:\n{feature.business_context or '(none provided)'}",
    ]
    if feature.reference_links:
        parts.append("REFERENCE LINKS:\n" + "\n".join(f"- {link}" for link in feature.reference_links))
    for attachment in feature.attachments:
        if attachment.extracted_text:
            parts.append(f"ATTACHMENT {attachment.filename}:\n{attachment.extracted_text[:ATTACHMENT_CHARS]}")
    return "\n\n".join(parts)


def approved_content(session: Session, feature_id: str, stage: str) -> dict:
    artifact = approvals.get_artifact(session, feature_id, stage)
    if artifact is None or artifact.approved_version_id is None:
        raise ConflictError(f"{stage} has no approved version yet")
    return session.get(ArtifactVersion, artifact.approved_version_id).content


def current(session: Session, feature_id: str, stage: str) -> tuple[Optional[Artifact], Optional[ArtifactVersion]]:
    artifact = approvals.get_artifact(session, feature_id, stage)
    if artifact is None:
        return None, None
    return artifact, approvals.current_version(session, artifact)


def as_json(content: dict) -> str:
    return json.dumps(content, ensure_ascii=False, indent=1)


def revision_block(previous: dict, feedback: list[str], manual_edits: list[str], mode: str) -> str:
    lines = [
        "REVISION INPUT",
        f"MODE: {mode}",
        "CURRENT VERSION (what the reviewer last saw; includes their manual edits):",
        as_json(previous),
    ]
    if manual_edits:
        lines.append("FIELDS THE REVIEWER EDITED BY HAND (preserve exactly unless feedback says otherwise): " + ", ".join(manual_edits))
    lines.append("REVIEWER FEEDBACK:\n" + ("\n".join(f"- {f}" for f in feedback) if feedback else "- (none)"))
    if mode == "regenerate":
        lines.append("The reviewer asked for a fresh draft: you may restructure freely, but keep manual edits and address all feedback.")
    if mode == "upstream_changed":
        lines.append("An upstream artifact was re-approved with changes. Update this artifact to stay consistent with it.")
    return "\n".join(lines)
