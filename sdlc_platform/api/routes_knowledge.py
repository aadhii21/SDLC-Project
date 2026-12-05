"""Application knowledge + feature history management."""
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from sdlc_platform.api import serializers as ser
from sdlc_platform.api.deps import current_principal
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import KnowledgeDocument
from sdlc_platform.services import knowledge
from sdlc_platform.services.auth import Principal
from sdlc_platform.services.errors import NotFoundError, ValidationFailedError

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])
EDITORS = {"pm", "tech_lead", "designer"}
DEFAULT_KNOWLEDGE_DIR = Path(__file__).resolve().parents[2] / "rag_knowledge"


class DocumentBody(BaseModel):
    domain: Literal["application", "feature_history"] = "application"
    category: str
    title: str = Field(min_length=3, max_length=300)
    content: str = Field(min_length=10, max_length=60000)
    authoritative: bool = True
    source_uri: Optional[str] = Field(default=None, max_length=800)
    tags: List[str] = Field(default_factory=list)


class SearchBody(BaseModel):
    query: str = Field(min_length=2, max_length=4000)
    domain: Literal["application", "feature_history"] = "application"
    include_historical: bool = False
    k: int = Field(default=8, ge=1, le=30)


class SupersedeBody(BaseModel):
    content: Optional[str] = Field(default=None, max_length=60000)
    title: Optional[str] = None


@router.get("/documents")
def list_documents(domain: Optional[str] = None, category: Optional[str] = None, status: Optional[str] = "active",
                   q: Optional[str] = Query(default=None, max_length=200), principal: Principal = Depends(current_principal)) -> List[dict]:
    with session_scope() as session:
        query = select(KnowledgeDocument).order_by(KnowledgeDocument.created_at.desc())
        if domain:
            query = query.where(KnowledgeDocument.domain == domain)
        if category:
            query = query.where(KnowledgeDocument.category == category)
        if status and status != "all":
            query = query.where(KnowledgeDocument.status == status)
        if q:
            query = query.where(KnowledgeDocument.title.ilike(f"%{q}%"))
        return [ser.knowledge_json(d) for d in session.scalars(query.limit(300))]


@router.get("/documents/{document_id}")
def get_document(document_id: str, principal: Principal = Depends(current_principal)) -> dict:
    with session_scope() as session:
        doc = session.get(KnowledgeDocument, document_id)
        if doc is None:
            raise NotFoundError("document not found")
        return ser.knowledge_json(doc, full=True)


@router.post("/documents", status_code=201)
def create_document(body: DocumentBody, principal: Principal = Depends(current_principal)) -> dict:
    principal.require(EDITORS, "add knowledge")
    with session_scope() as session:
        doc = knowledge.upsert_document(
            session, domain=body.domain, category=body.category, title=body.title, content=body.content,
            source_uri=body.source_uri or f"manual:{body.domain}:{body.title.lower()}", source_type="manual",
            authoritative=body.authoritative, tags=body.tags, actor=principal.user_id)
        return ser.knowledge_json(doc)


@router.post("/upload", status_code=201)
async def upload_document(file: UploadFile = File(...), category: str = Form(...), domain: str = Form("application"),
                          authoritative: bool = Form(True), principal: Principal = Depends(current_principal)) -> dict:
    principal.require(EDITORS, "upload knowledge")
    if not (file.filename or "").lower().endswith((".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".sql")):
        raise ValidationFailedError("knowledge uploads must be text (.md .txt .json .yaml .csv .sql)")
    data = await file.read()
    if len(data) > 2_000_000:
        raise ValidationFailedError("knowledge file exceeds 2 MB")
    with session_scope() as session:
        doc = knowledge.upsert_document(
            session, domain=domain, category=category, title=Path(file.filename).stem, content=data.decode("utf-8", "replace"),
            source_uri=f"upload:{domain}:{file.filename}", source_type="upload", source_name=file.filename,
            authoritative=authoritative, actor=principal.user_id)
        return ser.knowledge_json(doc)


@router.post("/documents/{document_id}/supersede")
def supersede_document(document_id: str, body: SupersedeBody, principal: Principal = Depends(current_principal)) -> dict:
    principal.require(EDITORS, "supersede knowledge")
    with session_scope() as session:
        replacement = {"content": body.content, **({"title": body.title} if body.title else {})} if body.content else None
        return ser.knowledge_json(knowledge.supersede(session, document_id, actor=principal.user_id, replacement=replacement))


@router.post("/search")
def search(body: SearchBody, principal: Principal = Depends(current_principal)) -> List[dict]:
    with session_scope() as session:
        hits = knowledge.search(session, body.query, domain=body.domain, include_historical=body.include_historical, k=body.k)
        return [{**ser.knowledge_json(h.document), "score": round(h.score, 4), "retrieval": h.retrieval} for h in hits]


@router.post("/ingest-defaults")
def ingest_defaults(principal: Principal = Depends(current_principal)) -> dict:
    """Index rag_knowledge/*.md as application knowledge (idempotent)."""
    principal.require({"admin", "tech_lead"}, "ingest default knowledge")
    with session_scope() as session:
        docs = knowledge.ingest_directory(session, DEFAULT_KNOWLEDGE_DIR, actor=principal.user_id)
        return {"documents": len(docs), "vector": knowledge.vector_status()}
