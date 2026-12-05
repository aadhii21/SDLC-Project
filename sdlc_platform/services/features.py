"""Feature intake: creation, attachments, listing."""
import hashlib
import mimetypes
from pathlib import Path
from typing import List, Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from config.settings import settings
from sdlc_platform.db.models import Application, Feature, FeatureAttachment
from sdlc_platform.services import history
from sdlc_platform.services.errors import NotFoundError, ValidationFailedError
from sdlc_platform.services.logs import log_event
from sdlc_platform.services.security import redact_sensitive

TEXT_TYPES = {".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".html", ".xml"}
ALLOWED_TYPES = TEXT_TYPES | {".pdf", ".docx", ".png", ".jpg", ".jpeg"}


def _next_key(session: Session) -> str:
    count = session.scalar(select(func.count(Feature.id))) or 0
    return f"FEAT-{count + 1:04d}"


def create_feature(session: Session, *, title: str, description: str, business_context: str,
                   reference_links: List[str], actor: str, application_key: Optional[str] = None) -> Feature:
    title, description = title.strip(), description.strip()
    if not 5 <= len(title) <= 300:
        raise ValidationFailedError("title must be 5-300 characters")
    if len(description) < 20:
        raise ValidationFailedError("description must be at least 20 characters")
    for link in reference_links:
        if not link.startswith(("https://", "http://")):
            raise ValidationFailedError(f"reference link must be http(s): {link}")
    application_id = None
    if application_key:
        app = session.scalar(select(Application).where(Application.key == application_key))
        if app is None:
            raise NotFoundError(f"application '{application_key}' not found")
        application_id = app.id

    description_clean, r1 = redact_sensitive(description)
    context_clean, r2 = redact_sensitive(business_context.strip())
    for attempt in range(3):  # key race between concurrent creators -> retry with next number
        feature = Feature(key=_next_key(session), title=title, description=description_clean,
                          business_context=context_clean, reference_links=reference_links[:20], status="draft",
                          created_by=actor, application_id=application_id)
        try:
            with session.begin_nested():
                session.add(feature)
                session.flush()
            break
        except IntegrityError:
            if attempt == 2:
                raise
    history.record_feature_request(session, feature)
    log_event(session, feature.id, "feature.created", f"{feature.key} created", actor=actor,
              data={"redactions": r1 + r2} if r1 + r2 else None)
    return feature


def _extract_text(path: Path, suffix: str) -> Optional[str]:
    if suffix in TEXT_TYPES:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader  # optional dependency
            return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
        except Exception:
            return None
    return None


def add_attachment(session: Session, feature_id: str, *, filename: str, data: bytes, content_type: Optional[str],
                   actor: str) -> FeatureAttachment:
    feature = session.get(Feature, feature_id)
    if feature is None:
        raise NotFoundError(f"feature {feature_id} not found")
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_TYPES:
        raise ValidationFailedError(f"file type {suffix or '(none)'} not allowed; allowed: {sorted(ALLOWED_TYPES)}")
    if len(data) > settings.max_upload_bytes:
        raise ValidationFailedError(f"file exceeds {settings.max_upload_bytes} bytes")
    digest = hashlib.sha256(data).hexdigest()
    storage = Path(settings.upload_dir) / digest[:2] / f"{digest}{suffix}"
    if not storage.exists():  # content-addressed: identical files stored once
        storage.parent.mkdir(parents=True, exist_ok=True)
        storage.write_bytes(data)
    text = _extract_text(storage, suffix)
    redactions = 0
    if text:
        text, redactions = redact_sensitive(text[:200_000])
    attachment = FeatureAttachment(
        feature_id=feature_id, filename=Path(filename).name[:300],
        content_type=content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream",
        size_bytes=len(data), sha256=digest, storage_path=str(storage), extracted_text=text,
        redactions=redactions, uploaded_by=actor,
    )
    session.add(attachment)
    log_event(session, feature_id, "feature.attachment", f"Attached {attachment.filename}" +
              (f" ({redactions} sensitive values redacted)" if redactions else ""), actor=actor)
    session.flush()
    return attachment
