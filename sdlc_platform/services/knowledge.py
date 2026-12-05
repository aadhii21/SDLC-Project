"""Knowledge ingestion + retrieval for two separate domains:

  application      -- architecture, modules, business rules, regulatory, API,
                      DB schema, workflows, design system, standards, QA docs
  feature_history  -- feature requests, approved/rejected artifacts, feedback,
                      decisions, promoted corrections

PostgreSQL is the system of record (status, versions, effective dates,
authoritative flag). Qdrant is a best-effort vector index over it: if
embeddings or Qdrant are unavailable, retrieval falls back to PostgreSQL
full-text search, so no workflow depends on the vector store being up.

Learning rules enforced here:
  * only approved artifacts / explicitly promoted corrections are authoritative;
  * rejected drafts and raw feedback are kept, but as historical-only records;
  * re-ingesting a changed source supersedes (never deletes) the old version.
"""
import hashlib
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from sqlalchemy import func, literal_column, or_, select, text
from sqlalchemy.orm import Session

from config.settings import settings
from sdlc_platform.db.models import KnowledgeDocument, KnowledgeSource, ReviewComment, utcnow
from sdlc_platform.services.errors import NotFoundError, ValidationFailedError
from sdlc_platform.services.security import redact_sensitive

logger = logging.getLogger(__name__)

DOMAINS = {"application", "feature_history"}
APPLICATION_CATEGORIES = {"architecture", "module", "business_rule", "regulatory", "api", "database",
                          "workflow", "design_system", "standard", "qa", "general"}
HISTORY_CATEGORIES = {"feature_request", "prd", "jira_plan", "design", "feedback", "decision", "correction"}
COLLECTIONS = {"application": "platform_application_knowledge", "feature_history": "platform_feature_history"}
MAX_CONTENT_CHARS = 60_000
FOLDER_CATEGORY = {"company": "standard", "backend": "standard", "frontend": "standard", "security": "standard",
                   "deployment": "standard", "devops": "standard", "design": "architecture", "testing": "qa",
                   "research": "general"}


@dataclass
class Hit:
    document: KnowledgeDocument
    score: float
    retrieval: str  # vector | keyword


def _hash(text_value: str) -> str:
    return hashlib.sha256(text_value.encode("utf-8")).hexdigest()


def _validate(domain: str, category: str) -> None:
    if domain not in DOMAINS:
        raise ValidationFailedError(f"domain must be one of {sorted(DOMAINS)}")
    allowed = APPLICATION_CATEGORIES if domain == "application" else HISTORY_CATEGORIES
    if category not in allowed:
        raise ValidationFailedError(f"category '{category}' invalid for {domain}; allowed {sorted(allowed)}")


def _source(session: Session, domain: str, name: str, source_type: str, uri: str, version: str) -> KnowledgeSource:
    source = session.scalar(select(KnowledgeSource).where(KnowledgeSource.domain == domain, KnowledgeSource.uri == uri))
    if source is None:
        source = KnowledgeSource(domain=domain, name=name[:300], source_type=source_type, uri=uri[:800], version=version)
        session.add(source)
        session.flush()
    elif source.version != version:
        source.version = version
    return source


def upsert_document(
    session: Session,
    *,
    domain: str,
    category: str,
    title: str,
    content: str,
    source_uri: str,
    source_type: str = "manual",
    source_name: Optional[str] = None,
    source_version: str = "1",
    authoritative: bool = False,
    status: str = "active",
    feature_id: Optional[str] = None,
    artifact_version_id: Optional[str] = None,
    tags: Sequence[str] = (),
    metadata: Optional[dict] = None,
    effective_from: Optional[datetime] = None,
    actor: str = "system",
    supersede_previous: bool = True,
) -> KnowledgeDocument:
    """Insert or version a document. Same source + same content = no-op.
    Same source + changed content = new active document, previous superseded."""
    _validate(domain, category)
    content = (content or "").strip()
    if not content:
        raise ValidationFailedError("knowledge content is empty")
    content, redactions = redact_sensitive(content[:MAX_CONTENT_CHARS])
    digest = _hash(f"{title}\n{content}")
    source = _source(session, domain, source_name or title, source_type, source_uri, source_version)

    existing = session.scalars(select(KnowledgeDocument).where(
        KnowledgeDocument.source_id == source.id, KnowledgeDocument.status.in_(("active", "rejected", "draft")),
    )).all()
    for doc in existing:
        if doc.content_hash == digest and doc.status == status:
            return doc

    document = KnowledgeDocument(
        source_id=source.id, domain=domain, category=category, title=title[:300], content=content,
        content_hash=digest, status=status, authoritative=authoritative and status == "active",
        effective_from=effective_from or utcnow(), source_version=source_version, feature_id=feature_id,
        artifact_version_id=artifact_version_id, tags=list(tags), metadata_=metadata or {},
        redactions=redactions, created_by=actor,
    )
    session.add(document)
    session.flush()
    if supersede_previous and status == "active":
        for doc in existing:
            if doc.status == "active":
                doc.status = "superseded"
                doc.effective_to = utcnow()
                doc.superseded_by_id = document.id
                _index_status(doc)
    _index(document)
    return document


def supersede(session: Session, document_id: str, *, actor: str, replacement: Optional[dict] = None) -> KnowledgeDocument:
    doc = session.get(KnowledgeDocument, document_id)
    if doc is None:
        raise NotFoundError(f"knowledge document {document_id} not found")
    new_doc = None
    if replacement:
        source = session.get(KnowledgeSource, doc.source_id) if doc.source_id else None
        new_doc = upsert_document(
            session, domain=doc.domain, category=replacement.get("category", doc.category),
            title=replacement.get("title", doc.title), content=replacement["content"],
            source_uri=(source.uri if source else f"manual:{doc.id}"), source_type=source.source_type if source else "manual",
            source_version=str(int(doc.source_version) + 1) if doc.source_version.isdigit() else f"{doc.source_version}+1",
            authoritative=doc.authoritative, feature_id=doc.feature_id, actor=actor, supersede_previous=False,
        )
    doc.status = "superseded"
    doc.effective_to = utcnow()
    doc.superseded_by_id = new_doc.id if new_doc else None
    _index_status(doc)
    return new_doc or doc


def promote_comment(session: Session, comment_id: str, *, actor: str, target: str, title: str,
                    content: Optional[str] = None) -> KnowledgeDocument:
    """The ONLY path by which reviewer feedback becomes reusable knowledge:
    an approver explicitly confirms it. target: business_rule | decision | correction."""
    comment = session.get(ReviewComment, comment_id)
    if comment is None:
        raise NotFoundError(f"comment {comment_id} not found")
    if comment.promoted_document_id:
        return session.get(KnowledgeDocument, comment.promoted_document_id)
    domain = "application" if target == "business_rule" else "feature_history"
    doc = upsert_document(
        session, domain=domain, category=target, title=title, content=content or comment.body,
        source_uri=f"comment:{comment.id}", source_type="manual", authoritative=True,
        feature_id=comment.feature_id, artifact_version_id=comment.artifact_version_id, actor=actor,
        metadata={"promoted_from_comment": comment.id, "original_author": comment.author},
    )
    comment.promoted_document_id = doc.id
    return doc


def ingest_directory(session: Session, root: Path, *, actor: str = "system") -> List[KnowledgeDocument]:
    """Application knowledge from Markdown files (rag_knowledge/ by default).
    Category comes from the parent folder; unchanged files are no-ops."""
    docs = []
    for path in sorted(root.rglob("*.md")):
        body = path.read_text(encoding="utf-8")
        category = FOLDER_CATEGORY.get(path.parent.name, path.parent.name if path.parent.name in APPLICATION_CATEGORIES else "general")
        docs.append(upsert_document(
            session, domain="application", category=category, title=path.stem.replace("_", " ").title(), content=body,
            source_uri=f"file:{path.relative_to(root.parent)}", source_type="file", source_name=path.name,
            source_version=_hash(body)[:12], authoritative=True, actor=actor, tags=[path.parent.name],
        ))
    return docs


# --- Retrieval --------------------------------------------------------------------

_TOKEN = re.compile(r"[a-z0-9]{3,}")


def _keyword_search(session: Session, query: str, domain: str, statuses: Sequence[str], categories, exclude_feature_id,
                    k: int) -> List[Hit]:
    base = select(KnowledgeDocument).where(KnowledgeDocument.domain == domain, KnowledgeDocument.status.in_(statuses))
    if categories:
        base = base.where(KnowledgeDocument.category.in_(categories))
    if exclude_feature_id:
        base = base.where(or_(KnowledgeDocument.feature_id.is_(None), KnowledgeDocument.feature_id != exclude_feature_id))

    if session.get_bind().dialect.name == "postgresql":
        terms = " OR ".join(sorted(set(_TOKEN.findall(query.lower())))[:40]) or query
        tsq = func.websearch_to_tsquery(literal_column("'english'"), terms)
        rank = func.ts_rank_cd(KnowledgeDocument.search_vector, tsq)
        rows = session.execute(base.add_columns(rank.label("rank")).where(KnowledgeDocument.search_vector.op("@@")(tsq))
                               .order_by(text("rank DESC")).limit(k)).all()
        return [Hit(row[0], float(row[1]), "keyword") for row in rows]

    # Portable fallback (SQLite in tests): token overlap.
    terms = set(_TOKEN.findall(query.lower()))
    scored = []
    for doc in session.scalars(base):
        words = set(_TOKEN.findall(f"{doc.title} {doc.content}".lower()))
        overlap = len(terms & words)
        if overlap:
            scored.append(Hit(doc, overlap / max(len(terms), 1), "keyword"))
    return sorted(scored, key=lambda h: h.score, reverse=True)[:k]


def search(
    session: Session,
    query: str,
    *,
    domain: str,
    categories: Optional[Iterable[str]] = None,
    include_historical: bool = False,
    exclude_feature_id: Optional[str] = None,
    k: int = 8,
) -> List[Hit]:
    """Active documents only, unless include_historical (feature history:
    rejected drafts are returned too, flagged non-authoritative)."""
    if domain not in DOMAINS:
        raise ValidationFailedError(f"domain must be one of {sorted(DOMAINS)}")
    statuses = ("active", "rejected") if include_historical else ("active",)
    categories = list(categories) if categories else None
    hits: dict[str, Hit] = {}
    for hit in _vector_search(session, query, domain, statuses, categories, exclude_feature_id, k):
        hits[hit.document.id] = hit
    if len(hits) < k:
        for hit in _keyword_search(session, query, domain, statuses, categories, exclude_feature_id, k):
            hits.setdefault(hit.document.id, hit)
    return sorted(hits.values(), key=lambda h: (h.document.authoritative, h.score), reverse=True)[:k]


# --- Vector index (best effort) ------------------------------------------------------

_qdrant = None
_vector_disabled_reason: Optional[str] = None
_vector_retry_at = 0.0
VECTOR_RETRY_SECONDS = 120


def _point_id(document_id: str) -> str:
    return str(uuid.UUID(hex=document_id))


def _vector_backend():
    """Qdrant client, or None while unavailable (re-probed every 2 minutes)."""
    global _qdrant, _vector_disabled_reason, _vector_retry_at
    if not settings.qdrant_url or not settings.gemini_api_key:
        _vector_disabled_reason = "QDRANT_URL or embedding key not configured"
        return None
    if _qdrant is None and time.monotonic() < _vector_retry_at:
        return None
    if _qdrant is None:
        try:
            from qdrant_client import QdrantClient
            from qdrant_client.models import Distance, VectorParams

            from ai_agents.gemini_embeddings import GEMINI_EMBEDDING_DIM

            client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None, timeout=10)
            for name in COLLECTIONS.values():
                if not client.collection_exists(name):
                    client.create_collection(name, vectors_config=VectorParams(size=GEMINI_EMBEDDING_DIM, distance=Distance.COSINE))
            _qdrant = client
        except Exception as error:
            _vector_disabled_reason = f"Qdrant unavailable: {error}"
            _vector_retry_at = time.monotonic() + VECTOR_RETRY_SECONDS
            logger.warning("Vector index unavailable, using keyword retrieval: %s", error)
            return None
        _vector_disabled_reason = None
    return _qdrant


def vector_status() -> dict:
    return {"enabled": _vector_backend() is not None, "reason": _vector_disabled_reason}


def _index(doc: KnowledgeDocument) -> None:
    client = _vector_backend()
    if client is None:
        return
    try:
        from qdrant_client.models import PointStruct

        from ai_agents.gemini_embeddings import get_gemini_embeddings

        vector = get_gemini_embeddings().embed_query(f"{doc.title}\n\n{doc.content[:8000]}")
        client.upsert(COLLECTIONS[doc.domain], points=[PointStruct(id=_point_id(doc.id), vector=vector, payload={
            "doc_id": doc.id, "status": doc.status, "authoritative": doc.authoritative,
            "category": doc.category, "feature_id": doc.feature_id or "",
        })])
        doc.indexed_at = utcnow()
    except Exception as error:
        logger.warning("Indexing %s failed (keyword retrieval still works): %s", doc.id, error)


def _index_status(doc: KnowledgeDocument) -> None:
    client = _vector_backend()
    if client is None or doc.indexed_at is None:
        return
    try:
        client.set_payload(COLLECTIONS[doc.domain], payload={"status": doc.status}, points=[_point_id(doc.id)])
    except Exception as error:
        logger.warning("Updating vector payload for %s failed: %s", doc.id, error)


def _vector_search(session, query, domain, statuses, categories, exclude_feature_id, k) -> List[Hit]:
    client = _vector_backend()
    if client is None:
        return []
    try:
        from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue

        from ai_agents.gemini_embeddings import get_gemini_embeddings

        must = [FieldCondition(key="status", match=MatchAny(any=list(statuses)))]
        if categories:
            must.append(FieldCondition(key="category", match=MatchAny(any=categories)))
        must_not = [FieldCondition(key="feature_id", match=MatchValue(value=exclude_feature_id))] if exclude_feature_id else []
        result = client.query_points(COLLECTIONS[domain], query=get_gemini_embeddings().embed_query(query), limit=k,
                                     query_filter=Filter(must=must, must_not=must_not))
        hits = []
        for point in result.points:
            doc = session.get(KnowledgeDocument, point.payload.get("doc_id"))
            if doc is not None and doc.status in statuses:  # Postgres status wins over a stale payload
                hits.append(Hit(doc, float(point.score), "vector"))
        return hits
    except Exception as error:
        logger.warning("Vector search failed, falling back to keyword retrieval: %s", error)
        return []
