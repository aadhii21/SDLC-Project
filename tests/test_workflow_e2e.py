"""End-to-end workflow through the HTTP API (Part 9 checklist).

Real: API, auth, approval engine, LangGraph graph + runner, knowledge,
idempotent Jira logic, design validation/compilation, Figma script batching.
Fake: LLM responses, Jira HTTP transport, Figma MCP transport."""
from sqlalchemy import delete, func, select

from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import JiraIssue, KnowledgeDocument
from sdlc_platform.services import jira_service
from tests.conftest import DESIGNER, LEAD, PM, VIEWER

FEATURE = {
    "title": "SIP pause and resume",
    "description": "Allow investors to pause an active SIP for 1 to 3 months instead of cancelling it.",
    "business_context": "SIP cancellations spike when investors face short-term cash crunches.",
    "reference_links": ["https://example.com/sip-research"],
}


async def _create(client, runner) -> str:
    response = await client.post("/api/features", json=FEATURE, headers=PM)
    assert response.status_code == 201, response.text
    feature_id = response.json()["id"]
    await runner.wait_idle(feature_id)
    return feature_id


async def _detail(client, fid):
    response = await client.get(f"/api/features/{fid}", headers=PM)
    assert response.status_code == 200, response.text
    return response.json()


async def _artifact(client, fid, stage):
    response = await client.get(f"/api/features/{fid}/artifacts/{stage}", headers=PM)
    assert response.status_code == 200, response.text
    return response.json()


async def _decide(client, runner, fid, stage, decision, headers=PM, **extra):
    art = await _artifact(client, fid, stage)
    pending = art["artifact"]["pending_approval"]
    assert pending, f"{stage} has no pending approval"
    response = await client.post(f"/api/approvals/{pending['id']}/decision", headers=headers, json={
        "decision": decision, "expected_version_id": art["artifact"]["current_version_id"], **extra})
    await runner.wait_idle(fid)
    return response


def _stage(detail, key):
    return next(s for s in detail["stages"] if s["key"] == key)


async def _to_jira_review(client, runner) -> str:
    fid = await _create(client, runner)
    assert (await _decide(client, runner, fid, "prd", "approved")).status_code == 200
    return fid


async def test_full_workflow_prd_jira_figma(client, runner, llm, jira, figma):
    # Application knowledge the PRD must use.
    r = await client.post("/api/knowledge/documents", headers=PM, json={
        "domain": "application", "category": "business_rule", "title": "SIP instalment cut-off",
        "content": "SIP instalment changes requested after 2 PM on a business day apply from the next cycle.",
    })
    assert r.status_code == 201

    # 1. PM creates a feature -> workflow starts -> PRD generated with knowledge.
    fid = await _create(client, runner)
    detail = await _detail(client, fid)
    assert detail["feature"]["status"] == "awaiting_approval"
    assert _stage(detail, "prd")["status"] == "awaiting_review"
    assert detail["run"]["waiting_on"] == {"kind": "approval", "stage": "prd"}
    prd = await _artifact(client, fid, "prd")
    v1 = prd["current"]
    assert v1["version_number"] == 1 and v1["source"] == "generated"
    assert any(k["title"] == "SIP instalment cut-off" for k in v1["generation_context"]["knowledge"])
    assert "SIP instalment cut-off" in llm.calls[0]["prompt"]
    rules = {r["text"]: r["basis"] for r in v1["content"]["business_rules"]}
    assert rules["Retrieved cut-off rule applies"] == "evidence"
    assert rules["Invented: pause allowed twice a year"] == "assumption"  # uncited claim downgraded
    assert v1["evaluation"]["passed"] is True

    # Approvals are protected.
    r = await client.post(f"/api/approvals/{prd['artifact']['pending_approval']['id']}/decision", headers=VIEWER,
                          json={"decision": "approved", "expected_version_id": v1["id"]})
    assert r.status_code == 403

    # 3. PRD is editable (optimistic concurrency).
    edited = {**v1["content"], "scope": ["Pause for 1-3 months", "Resume early"]}
    r = await client.put(f"/api/artifacts/{prd['artifact']['id']}", headers=PM,
                         json={"base_version_id": v1["id"], "content": edited, "change_summary": "scope"})
    assert r.status_code == 200 and r.json()["created"]
    r = await client.put(f"/api/artifacts/{prd['artifact']['id']}", headers=PM,
                         json={"base_version_id": v1["id"], "content": edited})
    assert r.status_code == 409

    # 4-5. Feedback -> revision that uses feedback and keeps manual edits.
    art = await _artifact(client, fid, "prd")
    await client.post(f"/api/artifacts/{art['artifact']['id']}/comments", headers=PM,
                      json={"body": "Mention mandate status", "kind": "change_request", "anchor": "dependencies"})
    r = await _decide(client, runner, fid, "prd", "changes_requested", feedback="Add the pause limit question")
    assert r.status_code == 200, r.text
    v3 = (await _artifact(client, fid, "prd"))["current"]
    assert v3["version_number"] == 3 and v3["source"] == "revision"
    assert v3["content"]["scope"] == ["Pause for 1-3 months", "Resume early"]  # manual edit preserved
    assert "Addressed: Add the pause limit question" in v3["content"]["open_questions"]
    assert "Addressed: dependencies: Mention mandate status" in v3["content"]["open_questions"]
    assert v3["generation_context"]["revision"]["manual_edits"] == ["scope"]

    # 6. Previous versions remain accessible.
    r = await client.get(f"/api/artifacts/{art['artifact']['id']}/versions/{v1['id']}", headers=PM)
    assert r.json()["content"]["scope"] == []

    # 7. Approved PRD enables Jira generation; nothing in Jira yet.
    assert (await _decide(client, runner, fid, "prd", "approved")).status_code == 200
    detail = await _detail(client, fid)
    assert _stage(detail, "prd")["status"] == "completed" and _stage(detail, "jira")["status"] == "awaiting_review"
    assert jira.issues == {}

    # 8. Jira preview is editable.
    plan_art = await _artifact(client, fid, "jira")
    plan = plan_art["current"]["content"]
    assert [t["team"] for t in plan["tasks"]] == ["frontend", "backend", "android", "qa"]
    plan["tasks"].append({"title": "Pause SIP iOS", "description": "iOS flow", "team": "ios", "priority": "High"})
    plan["tasks"][0]["priority"] = "Highest"
    r = await client.put(f"/api/artifacts/{plan_art['artifact']['id']}", headers=LEAD,
                         json={"base_version_id": plan_art["current"]["id"], "content": plan})
    assert r.status_code == 200
    plan_v2 = (await _artifact(client, fid, "jira"))["current"]["content"]
    assert [t["item_key"] for t in plan_v2["tasks"]] == ["T1", "T2", "T3", "T4", "T5"]

    # 9. Issues are created only after approval.
    assert (await _decide(client, runner, fid, "jira", "approved", headers=LEAD)).status_code == 200
    detail = await _detail(client, fid)
    assert len(jira.issues) == 6 and _stage(detail, "jira")["status"] == "completed"
    created = {i["plan_item_key"]: i for i in detail["jira_issues"]}
    assert created["epic"]["issue_key"] and all(i["parent_issue_key"] == created["epic"]["issue_key"]
                                                for k, i in created.items() if k != "epic")
    assert all(i["issue_url"].startswith("https://example.atlassian.net/browse/") for i in detail["jira_issues"])

    # 11. Web and mobile designs start independently and render through MCP with genuine references.
    assert _stage(detail, "design_web")["status"] == "awaiting_review"
    assert _stage(detail, "design_mobile")["status"] == "awaiting_review"
    refs = {r["design_type"]: r for r in detail["figma_references"]}
    web_ref, mobile_ref = refs["web"], refs["mobile"]
    assert web_ref["status"] == "completed" and web_ref["verified"]
    assert {f["breakpoint"] for f in web_ref["frames"]} == {"desktop"}      # web: desktop/tablet only
    assert {f["breakpoint"] for f in mobile_ref["frames"]} == {"mobile"}    # mobile: mobile only
    assert web_ref["file_url"] == "https://www.figma.com/design/AbCdEfGhIjKlMnOpQrStUv12"
    assert web_ref["page_url"].startswith(web_ref["file_url"] + "?node-id=")
    assert web_ref["page_name"].endswith("/ WEB / v1") and mobile_ref["page_name"].endswith("/ MOBILE / v1")
    design_v1 = (await _artifact(client, fid, "design_web"))["current"]
    assert design_v1["generation_context"]["design_system"]["source"] == "figma"
    assert design_v1["generation_context"]["design_type"] == "web"
    assert design_v1["content"]["ambiguities"] == ["What if the mandate is already cancelled?"]

    # 12. Targeted web feedback -> only that screen regenerated, new Figma page; mobile untouched.
    r = await _decide(client, runner, fid, "design_web", "changes_requested", headers=DESIGNER,
                      feedback="Clarify the pause duration picker", target_screens=["Pause SIP"])
    assert r.status_code == 200, r.text
    design_v2 = (await _artifact(client, fid, "design_web"))["current"]
    screens = {s["screen_name"]: s for s in design_v2["content"]["screens"]}
    assert screens["Pause SIP"]["purpose"].endswith("(revised)") and screens["Pause SIP"]["status"] == "modified"
    assert not screens["Pause Confirmation"]["purpose"].endswith("(revised)")
    detail = await _detail(client, fid)
    assert len(detail["figma_references"]) == 3  # web v1 + web v2 + mobile v1, previous pages preserved
    assert sum("/ WEB / v2" in s for s in figma.scripts) == 1 and sum("/ WEB / v1" in s for s in figma.scripts) == 1
    assert (await _artifact(client, fid, "design_mobile"))["current"]["version_number"] == 1

    # Approving both design types completes the milestone.
    assert (await _decide(client, runner, fid, "design_web", "approved", headers=DESIGNER)).status_code == 200
    detail = await _detail(client, fid)
    assert detail["feature"]["status"] == "awaiting_approval"  # mobile still awaiting review
    assert (await _decide(client, runner, fid, "design_mobile", "approved", headers=DESIGNER)).status_code == 200
    detail = await _detail(client, fid)
    assert detail["feature"]["status"] == "completed"
    assert {r["lane"]: r["status"] for r in detail["runs"]} == {
        "main": "completed", "design_web": "completed", "design_mobile": "completed"}
    dashboard = (await client.get("/api/dashboard", headers=PM)).json()
    assert dashboard["counts"]["approved"] == 1 and dashboard["counts"]["total"] == 1

    # Learning: approved artifacts become authoritative feature history.
    with session_scope() as session:
        approved = session.scalars(select(KnowledgeDocument).where(
            KnowledgeDocument.feature_id == fid, KnowledgeDocument.authoritative.is_(True))).all()
        assert {d.category for d in approved} == {"prd", "jira_plan", "design"}


async def test_similar_feature_history_feeds_next_feature(client, runner, llm, jira, figma):
    first = await _to_jira_review(client, runner)
    r = await client.post("/api/features", headers=PM, json={**FEATURE, "title": "SIP pause for NRI investors"})
    second = r.json()["id"]
    await runner.wait_idle(second)
    detail = await _detail(client, second)
    assert any(rel["feature_id"] == first for rel in detail["related_features"])
    prompt = llm.calls[-2]["prompt"]  # PRD generation prompt of the second feature (last call is the evaluator)
    assert "SIMILAR PREVIOUS FEATURES" in prompt and "AUTHORITATIVE - approved" in prompt


async def test_jira_partial_failure_retry_without_duplicates(client, runner, llm, jira, figma):
    fid = await _to_jira_review(client, runner)
    jira.fail_summaries = {"Pause SIP API"}
    await _decide(client, runner, fid, "jira", "approved", headers=LEAD)
    detail = await _detail(client, fid)
    assert _stage(detail, "jira")["status"] == "failed"
    assert detail["run"]["waiting_on"]["kind"] == "retry"
    assert len(jira.issues) == 4  # epic + 3 successful tasks preserved

    jira.fail_summaries = set()
    r = await client.post(f"/api/features/{fid}/stages/jira/retry", headers=LEAD)
    assert r.status_code == 200, r.text
    await runner.wait_idle(fid)
    detail = await _detail(client, fid)
    assert _stage(detail, "jira")["status"] == "completed" and len(jira.issues) == 5

    # 10. Duplicate prevention: re-running creation creates nothing new ...
    plan_version = (await _artifact(client, fid, "jira"))["artifact"]["approved_version_id"]
    result = await jira_service.create_issues(fid, plan_version, "ref", actor="test")
    assert result.created == [] and len(result.reused) == 5 and len(jira.issues) == 5
    # ... even if our DB lost the record (recovered via the Jira label).
    with session_scope() as session:
        session.execute(delete(JiraIssue).where(JiraIssue.plan_item_key == "T1"))
    result = await jira_service.create_issues(fid, plan_version, "ref", actor="test")
    assert result.created == [] and len(jira.issues) == 5
    with session_scope() as session:
        assert session.scalar(select(func.count(JiraIssue.id)).where(JiraIssue.feature_id == fid)) == 5


async def test_retry_is_refused_when_nothing_failed(client, runner, llm, jira, figma):
    fid = await _create(client, runner)
    r = await client.post(f"/api/features/{fid}/stages/jira/retry", headers=PM)
    assert r.status_code == 409


async def test_jira_not_configured_blocks_then_recovers(client, runner, llm, figma, monkeypatch, jira):
    from config.settings import settings
    monkeypatch.setattr(settings, "jira_api_token", "")
    fid = await _to_jira_review(client, runner)
    await _decide(client, runner, fid, "jira", "approved", headers=LEAD)
    detail = await _detail(client, fid)
    assert _stage(detail, "jira")["status"] == "failed" and "not configured" in _stage(detail, "jira")["detail"]
    assert jira.issues == {}
    monkeypatch.setattr(settings, "jira_api_token", "x")
    await client.post(f"/api/features/{fid}/stages/jira/retry", headers=LEAD)
    await runner.wait_idle(fid)
    assert len(jira.issues) == 5


async def test_figma_unavailable_never_claims_success(client, runner, llm, jira, figma):
    figma.can_write = False
    fid = await _to_jira_review(client, runner)
    await _decide(client, runner, fid, "jira", "approved", headers=LEAD)
    detail = await _detail(client, fid)
    assert {r["status"] for r in detail["figma_references"]} == {"not_configured"}
    assert all(r["file_url"] is None and r["page_url"] is None and r["frames"] == [] for r in detail["figma_references"])
    for stage in ("design_web", "design_mobile"):
        r = await _decide(client, runner, fid, stage, "approved", headers=DESIGNER)
        assert r.status_code == 409 and "Figma render" in r.json()["detail"]
        r = await _decide(client, runner, fid, stage, "approved", headers=DESIGNER, allow_spec_only=True)
        assert r.status_code == 200
    assert (await _detail(client, fid))["feature"]["status"] == "completed"


async def test_reject_stops_workflow_and_is_not_learned(client, runner, llm, jira, figma):
    fid = await _create(client, runner)
    r = await _decide(client, runner, fid, "prd", "rejected", feedback="Out of scope this quarter")
    assert r.status_code == 200
    detail = await _detail(client, fid)
    assert detail["feature"]["status"] == "rejected" and detail["run"]["status"] == "completed"
    with session_scope() as session:
        docs = session.scalars(select(KnowledgeDocument).where(KnowledgeDocument.feature_id == fid,
                                                              KnowledgeDocument.category == "prd")).all()
        assert docs and all(d.status == "rejected" and not d.authoritative for d in docs)


async def test_regenerate_endpoint(client, runner, llm, jira, figma):
    fid = await _create(client, runner)
    r = await client.post(f"/api/features/{fid}/stages/prd/regenerate", headers=PM, json={"feedback": "Shorter please"})
    assert r.status_code == 200, r.text
    await runner.wait_idle(fid)
    current = (await _artifact(client, fid, "prd"))["current"]
    assert current["version_number"] == 2 and current["source"] == "regenerated"


async def test_editing_approved_prd_requires_reapproval_and_resumes(client, runner, llm, jira, figma):
    fid = await _to_jira_review(client, runner)
    prd = await _artifact(client, fid, "prd")
    content = {**prd["current"]["content"], "summary": "Edited after approval"}
    r = await client.put(f"/api/artifacts/{prd['artifact']['id']}", headers=PM,
                         json={"base_version_id": prd["current"]["id"], "content": content})
    assert r.status_code == 200
    await runner.wait_idle(fid)
    detail = await _detail(client, fid)
    assert _stage(detail, "prd")["artifact"]["approved_version_id"] is None
    assert detail["run"]["waiting_on"] == {"kind": "approval", "stage": "prd"}
    await _decide(client, runner, fid, "prd", "approved")
    jira_art = await _artifact(client, fid, "jira")
    assert jira_art["current"]["version_number"] == 2 and jira_art["current"]["source"] == "revision"


async def test_input_validation(client, runner, llm):
    r = await client.post("/api/features", headers=PM, json={**FEATURE, "description": "too short"})
    assert r.status_code == 422
    r = await client.post("/api/features", headers=PM, json={**FEATURE, "reference_links": ["javascript:alert(1)"]})
    assert r.status_code == 422
    r = await client.post("/api/features", headers=VIEWER, json=FEATURE)
    assert r.status_code == 403
    r = await client.get("/api/features")
    assert r.status_code == 401
