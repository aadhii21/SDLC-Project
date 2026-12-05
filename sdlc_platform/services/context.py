"""Context packs for generation (skills/application_analysis/SKILL.md, in code).

Every item gets a short id (K1..Kn) the LLM must cite. Items are labelled
AUTHORITATIVE (approved/confirmed) or HISTORICAL-ONLY (rejected drafts, raw
feedback) so the model can't mistake history for fact. Real repository
sources are read through the repository provider, not from embeddings.
"""
import asyncio
import logging
from dataclasses import dataclass, field
from typing import List, Optional

from sqlalchemy import delete
from sqlalchemy.orm import Session

from config.settings import settings
from integrations.repository import RepositoryError, get_repository_provider
from sdlc_platform.db.models import Feature, FeatureRelationship
from sdlc_platform.services import knowledge

logger = logging.getLogger(__name__)

SNIPPET_CHARS = 1800
STAGE_QUERIES = {
    "prd": dict(app=["business_rule", "regulatory", "module", "api", "database", "workflow", "architecture", "standard", "general"],
                history=["prd", "decision", "correction", "feature_request", "feedback"]),
    "jira": dict(app=["architecture", "module", "standard", "qa"], history=["jira_plan", "decision", "correction", "feedback"]),
    "design": dict(app=["design_system", "workflow", "module", "standard"], history=["design", "decision", "correction", "feedback"]),
}


@dataclass
class ContextItem:
    ref: str
    title: str
    domain: str
    category: str
    authoritative: bool
    status: str
    snippet: str
    score: float
    retrieval: str
    document_id: Optional[str] = None
    feature_id: Optional[str] = None


@dataclass
class ContextPack:
    items: List[ContextItem] = field(default_factory=list)
    similar_features: List[dict] = field(default_factory=list)
    repository_notes: List[str] = field(default_factory=list)

    def prompt(self) -> str:
        if not self.items and not self.repository_notes:
            return ("APPLICATION KNOWLEDGE: none retrieved. Treat every business rule, limit and regulatory statement "
                    "as unknown unless stated in the feature request.")
        app = [i for i in self.items if i.domain == "application"]
        hist = [i for i in self.items if i.domain == "feature_history"]
        out = []
        if app:
            out.append("APPLICATION KNOWLEDGE:")
            out += [f"[{i.ref}] ({'AUTHORITATIVE' if i.authoritative else 'UNCONFIRMED'}; {i.category}) {i.title}\n{i.snippet}" for i in app]
        if self.similar_features:
            out.append("\nSIMILAR PREVIOUS FEATURES:")
            out += [f"- {f['key']}: {f['title']} (similarity {f['score']:.2f}, status {f['status']})" for f in self.similar_features]
        if hist:
            out.append("\nFEATURE HISTORY:")
            out += [f"[{i.ref}] ({'AUTHORITATIVE - approved' if i.authoritative else 'HISTORICAL-ONLY - not a fact'}; {i.category}) "
                    f"{i.title}\n{i.snippet}" for i in hist]
        if self.repository_notes:
            out.append("\nREPOSITORY SOURCES (current code is the source of truth):")
            out += self.repository_notes
        return "\n\n".join(out)

    def trace(self) -> dict:
        """Stored on the generated version for traceability."""
        return {
            "knowledge": [{"ref": i.ref, "document_id": i.document_id, "title": i.title, "domain": i.domain,
                           "category": i.category, "authoritative": i.authoritative, "retrieval": i.retrieval,
                           "score": round(i.score, 4)} for i in self.items],
            "similar_features": self.similar_features,
            "repository_sources": len(self.repository_notes),
        }


def feature_query(feature: Feature) -> str:
    return "\n".join(filter(None, [feature.title, feature.description, feature.business_context]))[:4000]


def build_context(session: Session, feature: Feature, stage: str, extra_query: str = "", k_app: int = 8,
                  k_hist: int = 8) -> ContextPack:
    query = f"{feature_query(feature)}\n{extra_query}".strip()
    spec = STAGE_QUERIES[stage]
    pack = ContextPack()
    app_hits = knowledge.search(session, query, domain="application", categories=spec["app"], k=k_app)
    hist_hits = knowledge.search(session, query, domain="feature_history", categories=spec["history"],
                                 include_historical=True, exclude_feature_id=feature.id, k=k_hist)
    for n, hit in enumerate(app_hits + hist_hits, start=1):
        doc = hit.document
        pack.items.append(ContextItem(
            ref=f"K{n}", title=doc.title, domain=doc.domain, category=doc.category,
            authoritative=doc.authoritative and doc.status == "active", status=doc.status,
            snippet=doc.content[:SNIPPET_CHARS], score=hit.score, retrieval=hit.retrieval,
            document_id=doc.id, feature_id=doc.feature_id,
        ))
    pack.similar_features = _similar_features(session, feature, query)
    return pack


def _similar_features(session: Session, feature: Feature, query: str, limit: int = 5) -> List[dict]:
    hits = knowledge.search(session, query, domain="feature_history", categories=["feature_request", "prd"],
                            include_historical=True, exclude_feature_id=feature.id, k=limit * 3)
    best: dict = {}
    for hit in hits:
        fid = hit.document.feature_id
        if fid and fid != feature.id and hit.score > best.get(fid, 0):
            best[fid] = hit.score
    session.execute(delete(FeatureRelationship).where(FeatureRelationship.feature_id == feature.id,
                                                      FeatureRelationship.source == "retrieval"))
    result = []
    for fid, score in sorted(best.items(), key=lambda kv: kv[1], reverse=True)[:limit]:
        other = session.get(Feature, fid)
        if other is None:
            continue
        session.add(FeatureRelationship(feature_id=feature.id, related_feature_id=fid, relation_type="similar",
                                        score=score, source="retrieval"))
        result.append({"feature_id": fid, "key": other.key, "title": other.title, "status": other.status, "score": score})
    return result


async def repository_notes(application_config: Optional[dict]) -> List[str]:
    """README + top-level layout of configured repositories (bounded)."""
    repos = (application_config or {}).get("repositories") or settings.csv(settings.bitbucket_repositories)
    if not repos:
        return []
    provider = get_repository_provider()
    if not provider.configured:
        return []

    async def one(repo: str) -> Optional[str]:
        try:
            tree = await provider.list_tree(repo)
            readme = next((e.path for e in tree if e.type == "file" and e.path.lower().startswith("readme")), None)
            body = (await provider.read_file(repo, readme))[:2500] if readme else ""
            layout = ", ".join(f"{e.path}{'/' if e.type == 'dir' else ''}" for e in tree[:60])
            return f"[repo:{repo}] top-level: {layout}\n{body}"
        except RepositoryError as error:
            logger.warning("Repository context for %s unavailable: %s", repo, error)
            return None

    notes = await asyncio.gather(*(one(r) for r in repos[:5]))
    return [n for n in notes if n]
