from pathlib import Path

from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import Feature, ReviewComment
from sdlc_platform.schemas.prd import PRDDocument, Statement
from sdlc_platform.services import knowledge
from sdlc_platform.services.security import redact_sensitive, scrub_secrets
from sdlc_platform.workflow.stage_prd import enforce_evidence


def test_redaction_removes_customer_identifiers():
    text, count = redact_sensitive(
        "PAN ABCPE1234F, account no 123456789012, card 4111 1111 1111 1111, call 9876543210, password: hunter2")
    assert "ABCPE1234F" not in text and "4111" not in text and "9876543210" not in text and "hunter2" not in text
    assert count >= 5


def test_scrub_secrets_in_logs():
    assert "xoxb" not in scrub_secrets("token=xoxb-123456789012-abc")


def test_reingesting_changed_source_supersedes_old_version():
    with session_scope() as session:
        first = knowledge.upsert_document(session, domain="application", category="business_rule", title="SIP cut-off",
                                          content="Cut-off is 2 PM", source_uri="doc:cutoff", authoritative=True)
        same = knowledge.upsert_document(session, domain="application", category="business_rule", title="SIP cut-off",
                                         content="Cut-off is 2 PM", source_uri="doc:cutoff", authoritative=True)
        assert same.id == first.id
        second = knowledge.upsert_document(session, domain="application", category="business_rule", title="SIP cut-off",
                                           content="Cut-off is 3 PM", source_uri="doc:cutoff", source_version="2", authoritative=True)
        assert first.status == "superseded" and first.superseded_by_id == second.id and first.effective_to is not None
        hits = knowledge.search(session, "SIP cut-off", domain="application")
        assert [h.document.id for h in hits] == [second.id]


def test_rejected_history_is_never_authoritative_and_hidden_by_default():
    with session_scope() as session:
        doc = knowledge.upsert_document(session, domain="feature_history", category="prd", title="Rejected SIP PRD",
                                        content="SIP rejected draft", source_uri="x", status="rejected", authoritative=True)
        assert doc.authoritative is False
        assert knowledge.search(session, "SIP rejected draft", domain="feature_history") == []
        assert knowledge.search(session, "SIP rejected draft", domain="feature_history", include_historical=True)


def test_only_explicit_promotion_turns_feedback_into_business_rule(engine):
    with session_scope() as session:
        feature = Feature(key="FEAT-0001", title="t" * 6, description="d" * 30, created_by="pm1")
        session.add(feature)
        session.flush()
        from sdlc_platform.services import approvals
        artifact = approvals.ensure_artifact(session, feature.id, "prd", "prd_document")
        version = approvals.add_version(session, artifact, {"title": "x"}, source="generated", created_by="ai")
        comment = approvals.add_comment(session, artifact.id, author="pm1", body="SIP pause max 3 months", kind="change_request")
        assert knowledge.search(session, "SIP pause max months", domain="application") == []
        doc = knowledge.promote_comment(session, comment.id, actor="pm1", target="business_rule", title="SIP pause limit")
        assert doc.domain == "application" and doc.authoritative
        assert session.get(ReviewComment, comment.id).promoted_document_id == doc.id
        assert knowledge.promote_comment(session, comment.id, actor="pm1", target="business_rule", title="dup").id == doc.id
        assert version.id


def test_default_knowledge_ingestion_is_idempotent():
    root = Path(__file__).resolve().parents[1] / "rag_knowledge"
    with session_scope() as session:
        first = knowledge.ingest_directory(session, root)
        second = knowledge.ingest_directory(session, root)
        assert len(first) >= 20 and [d.id for d in first] == [d.id for d in second]


def test_invented_evidence_is_downgraded_to_assumption():
    prd = PRDDocument(title="t", summary="s", problem_statement="p", business_objective="o", business_rules=[
        Statement(text="real", basis="evidence", source_refs=["K1"]),
        Statement(text="invented", basis="evidence", source_refs=["K42"]),
    ])
    fixed, downgraded = enforce_evidence(prd, {"K1"})
    assert [s.basis for s in fixed.business_rules] == ["evidence", "assumption"]
    assert downgraded == ["invented"]
