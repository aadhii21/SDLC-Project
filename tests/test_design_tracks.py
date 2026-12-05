"""Independent web and mobile design tracks through the HTTP API.

Covers the design-track requirements end to end: independent generation,
numbering, feedback, approval and Figma pages per design type; history that
survives reloads; reject -> new version; failure -> retry without duplicates;
and the generic node lifecycle (generate / gate / revise / approved /
rejected / failed) for both design stages.

Real: API, approval engine, LangGraph graph + runner, design validation and
Figma script compilation. Fake: LLM, Jira HTTP and Figma MCP transports."""
import asyncio

from sqlalchemy import func, select

from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import ArtifactVersion, FigmaReference
from sdlc_platform.workflow.graph import build_graph
from sdlc_platform.workflow.registry import DESIGN_STAGES, STAGES, lane_of, next_stage
from tests.conftest import DESIGNER, LEAD, PM, VIEWER
from tests.test_workflow_e2e import FEATURE, _decide, _detail, _stage

NODE_SUFFIXES = ("generate", "gate", "revise", "approved", "rejected", "failed")


async def _to_designs(client, runner) -> str:
    """Feature with approved PRD + Jira plan; both design lanes awaiting review."""
    response = await client.post("/api/features", json=FEATURE, headers=PM)
    fid = response.json()["id"]
    await runner.wait_idle(fid)
    assert (await _decide(client, runner, fid, "prd", "approved")).status_code == 200
    assert (await _decide(client, runner, fid, "jira", "approved", headers=LEAD)).status_code == 200
    return fid


async def _track(client, fid, design_type) -> dict:
    response = await client.get(f"/api/features/{fid}/designs/{design_type}", headers=DESIGNER)
    assert response.status_code == 200, response.text
    return response.json()


async def _post(client, runner, fid, path, body=None, headers=DESIGNER):
    response = await client.post(f"/api/features/{fid}/designs/{path}", json=body or {}, headers=headers)
    await runner.wait_idle(fid)
    return response


def _numbers(track: dict) -> list:
    return [v["version_number"] for v in track["versions"]]


def _prompts(llm, design_type: str) -> list:
    marker = f"DESIGN TYPE: {design_type.upper()}"
    return [c["prompt"] for c in llm.calls if marker in c["prompt"]]


# --- graph structure (regression) ----------------------------------------------------------

def test_every_stage_keeps_the_six_generic_nodes():
    graph = build_graph()
    for stage in STAGES:
        assert {f"{stage.key}_{suffix}" for suffix in NODE_SUFFIXES} <= set(graph.nodes)
    assert set(graph.nodes) == {f"{s.key}_{x}" for s in STAGES for x in NODE_SUFFIXES} | {"complete"}
    assert [s.key for s in STAGES] == ["prd", "jira", "design_web", "design_mobile"]
    assert next_stage("prd").key == "jira" and next_stage("jira") is None
    assert {s.key: lane_of(s.key) for s in STAGES} == {
        "prd": "main", "jira": "main", "design_web": "design_web", "design_mobile": "design_mobile"}
    jira = next(s for s in STAGES if s.key == "jira")
    assert set(jira.then_start) == set(DESIGN_STAGES.values())


# --- spec scenarios 1-6 and 10 -------------------------------------------------------------

async def test_web_and_mobile_are_generated_revised_and_approved_independently(client, runner, llm, jira, figma):
    fid = await _to_designs(client, runner)

    # 1. Web v1 and Mobile v1 generated independently, each on its own Figma page.
    web, mobile = await _track(client, fid, "web"), await _track(client, fid, "mobile")
    for track, label in ((web, "WEB"), (mobile, "MOBILE")):
        (v1,) = track["versions"]
        assert v1["version_number"] == 1 and v1["version_type"] == "initial"
        assert v1["approval_status"] == "pending_review" and v1["generation_status"] == "generated"
        assert v1["figma_page_name"].endswith(f"/ {label} / v1") and v1["figma_page_url"] != v1["figma_file_url"]
        assert track["latest_approved"] is None and track["latest_version_id"] == v1["id"]

    # 2. Web v2 from web feedback; mobile untouched and never sees web feedback.
    r = await _post(client, runner, fid, "web/revise", {"feedback": "Make the confirm button larger"})
    assert r.status_code == 202, r.text
    web, mobile = await _track(client, fid, "web"), await _track(client, fid, "mobile")
    assert _numbers(web) == [2, 1] and _numbers(mobile) == [1]
    assert web["versions"][0]["revision_feedback"] == ["Make the confirm button larger"]
    assert web["versions"][1]["approval_status"] == "changes_requested"
    assert mobile["versions"][0]["approval_status"] == "pending_review"

    # 3. Mobile v2 from mobile feedback; web untouched and never sees mobile feedback.
    r = await _post(client, runner, fid, "mobile/revise", {"feedback": "Use a bottom sheet for the picker"})
    assert r.status_code == 202, r.text
    web, mobile = await _track(client, fid, "web"), await _track(client, fid, "mobile")
    assert _numbers(web) == [2, 1] and _numbers(mobile) == [2, 1]  # 5. independent numbering
    assert not any("bottom sheet" in p for p in _prompts(llm, "web"))
    assert not any("confirm button larger" in p for p in _prompts(llm, "mobile"))

    # 6. Approving web v2 does not touch mobile.
    r = await _post(client, runner, fid, f"web/versions/{web['versions'][0]['id']}/approve")
    assert r.status_code == 200, r.text
    web, mobile = await _track(client, fid, "web"), await _track(client, fid, "mobile")
    assert web["latest_approved"]["version_number"] == 2 and web["status"] == "completed"
    assert mobile["latest_approved"] is None and mobile["versions"][0]["approval_status"] == "pending_review"
    assert (await _detail(client, fid))["feature"]["status"] == "awaiting_approval"

    # 4 + 10. Every version keeps its own Figma page; history comes back from the database.
    with session_scope() as session:
        refs = session.scalars(select(FigmaReference).where(FigmaReference.feature_id == fid)).all()
        assert len(refs) == 4 and len({r.page_node_id for r in refs}) == 4
        assert {(r.design_type, r.page_name.split(" / ", 1)[1]) for r in refs} == {
            ("web", "WEB / v1"), ("web", "WEB / v2"), ("mobile", "MOBILE / v1"), ("mobile", "MOBILE / v2")}
    for entry in web["versions"] + mobile["versions"]:
        detail = (await client.get(f"/api/features/{fid}/designs/{entry['design_type']}/versions/{entry['id']}",
                                   headers=VIEWER)).json()
        assert detail["figma_page_url"] == entry["figma_page_url"] and detail["content"]["screens"]


async def test_new_revision_does_not_replace_latest_approved(client, runner, llm, jira, figma):
    fid = await _to_designs(client, runner)
    web = await _track(client, fid, "web")
    assert (await _post(client, runner, fid, f"web/versions/{web['versions'][0]['id']}/approve")).status_code == 200

    # Revise after approval: v2 awaits review, v1 stays the approved reference.
    assert (await _post(client, runner, fid, "web/revise", {"feedback": "Add a resume-early link"})).status_code == 202
    web = await _track(client, fid, "web")
    assert _numbers(web) == [2, 1]
    assert web["latest_approved"]["version_number"] == 1 and web["versions"][0]["approval_status"] == "pending_review"
    assert web["versions"][0]["revision_feedback"] == ["Add a resume-early link"]
    assert (await _client_get_approved(client, fid, "web"))["version_number"] == 1

    # Only the version awaiting review can be approved.
    r = await _post(client, runner, fid, f"web/versions/{web['versions'][1]['id']}/approve")
    assert r.status_code == 409
    assert (await _post(client, runner, fid, f"web/versions/{web['versions'][0]['id']}/approve")).status_code == 200
    web = await _track(client, fid, "web")
    assert web["latest_approved"]["version_number"] == 2
    assert [v["approval_status"] for v in web["versions"]] == ["approved", "approved"]


async def _client_get_approved(client, fid, design_type) -> dict:
    response = await client.get(f"/api/features/{fid}/designs/{design_type}/approved", headers=PM)
    assert response.status_code == 200, response.text
    return response.json()


# --- spec scenarios 7-8: Generate -> Gate -> Rejected -> Revise -> Gate -> Approved ---------

async def test_rejected_design_gets_a_new_version_and_history_is_kept(client, runner, llm, jira, figma):
    fid = await _to_designs(client, runner)
    web = await _track(client, fid, "web")

    r = await _post(client, runner, fid, f"web/versions/{web['versions'][0]['id']}/reject", {"feedback": "Wrong flow entirely"})
    assert r.status_code == 200, r.text
    detail = await _detail(client, fid)
    assert _stage(detail, "design_web")["status"] == "rejected"
    assert _stage(detail, "design_mobile")["status"] == "awaiting_review"  # mobile unaffected
    assert detail["feature"]["status"] == "awaiting_approval"              # a rejected design is not terminal

    # Generate after rejection -> v2, built with the rejection feedback (web only).
    assert (await _post(client, runner, fid, "web/generate")).status_code == 202
    web = await _track(client, fid, "web")
    assert _numbers(web) == [2, 1] and web["versions"][0]["source"] == "regenerated"
    assert web["versions"][0]["revision_feedback"] == ["Wrong flow entirely"]
    assert web["versions"][1]["approval_status"] == "rejected" and web["versions"][1]["figma_page_url"]

    # Reject v2, then Revise (no review open) -> v3 -> approve.
    r = await _post(client, runner, fid, f"web/versions/{web['versions'][0]['id']}/reject", {"feedback": "Still unclear"})
    assert r.status_code == 200
    r = await _post(client, runner, fid, "web/revise", {"feedback": "Single screen with a duration picker"})
    assert r.status_code == 202, r.text
    web = await _track(client, fid, "web")
    assert _numbers(web) == [3, 2, 1]
    assert "Single screen with a duration picker" in web["versions"][0]["revision_feedback"]
    assert (await _post(client, runner, fid, f"web/versions/{web['versions'][0]['id']}/approve")).status_code == 200
    web = await _track(client, fid, "web")
    assert web["latest_approved"]["version_number"] == 3
    assert [v["approval_status"] for v in web["versions"]] == ["approved", "rejected", "rejected"]
    assert all(v["figma_page_url"] for v in web["versions"])  # 8. earlier versions remain available
    assert _numbers(await _track(client, fid, "mobile")) == [1]


# --- spec scenario 9 + Generate -> Failed -> Retry -----------------------------------------

async def test_figma_failure_retry_creates_no_duplicates(client, runner, llm, jira, figma):
    figma.fail_frame_builds = 1  # the first frame build of the first design render fails
    fid = await _to_designs(client, runner)
    tracks = {t: await _track(client, fid, t) for t in ("web", "mobile")}
    failed = [t for t, track in tracks.items() if track["versions"][0]["generation_status"] == "failed"]
    assert len(failed) == 1
    design_type = failed[0]
    assert (await _post(client, runner, fid, f"{design_type}/versions/{tracks[design_type]['versions'][0]['id']}/approve")
            ).status_code == 409  # never approved while its Figma render failed

    # Two concurrent retries: one render, one page, one version.
    responses = await asyncio.gather(*(client.post(f"/api/features/{fid}/designs/{design_type}/render", headers=DESIGNER)
                                       for _ in range(2)))
    assert all(r.status_code == 200 for r in responses)
    track = await _track(client, fid, design_type)
    assert _numbers(track) == [1] and track["versions"][0]["generation_status"] == "generated"
    page_name = track["versions"][0]["figma_page_name"]
    page_scripts = [s for s in figma.scripts if s.startswith("const NAME") and page_name in s.split("\n", 1)[0]]
    assert len(page_scripts) == 2  # failed attempt + exactly one retry (the concurrent one was refused)
    assert len(track["versions"][0]["figma_page_url"].split("node-id=")) == 2
    with session_scope() as session:
        assert session.scalar(select(func.count(FigmaReference.id)).where(FigmaReference.feature_id == fid)) == 2
    # A completed page is never rebuilt.
    scripts_before = len(figma.scripts)
    assert (await client.post(f"/api/features/{fid}/designs/{design_type}/render", headers=DESIGNER)).status_code == 200
    assert len(figma.scripts) == scripts_before


async def test_generation_failure_retries_only_that_design_type(client, runner, llm, jira, figma):
    llm.fail_when = {"DESIGN TYPE: WEB"}
    fid = await _to_designs(client, runner)
    detail = await _detail(client, fid)
    assert _stage(detail, "design_web")["status"] == "failed"
    assert _stage(detail, "design_mobile")["status"] == "awaiting_review"
    runs = {r["lane"]: r for r in detail["runs"]}
    assert runs["design_web"]["waiting_on"]["kind"] == "retry"
    assert runs["design_mobile"]["waiting_on"] == {"kind": "approval", "stage": "design_mobile"}

    llm.fail_when = set()
    r = await client.post(f"/api/features/{fid}/stages/design_web/retry", headers=DESIGNER)
    assert r.status_code == 200, r.text
    await runner.wait_idle(fid)
    web = await _track(client, fid, "web")
    assert _numbers(web) == [1] and web["status"] == "awaiting_review"
    with session_scope() as session:  # retry did not duplicate any version
        assert session.scalar(select(func.count(ArtifactVersion.id))) == 2 + 2  # prd + jira + web + mobile


# --- guards --------------------------------------------------------------------------------

async def test_design_actions_are_guarded(client, runner, llm, jira, figma):
    response = await client.post("/api/features", json=FEATURE, headers=PM)
    fid = response.json()["id"]
    await runner.wait_idle(fid)
    r = await _post(client, runner, fid, "web/generate")
    assert r.status_code == 409 and "Jira plan must be approved" in r.json()["detail"]

    await _decide(client, runner, fid, "prd", "approved")
    await _decide(client, runner, fid, "jira", "approved", headers=LEAD)
    r = await _post(client, runner, fid, "web/generate")
    assert r.status_code == 409 and "awaiting review" in r.json()["detail"]  # no duplicate generation
    assert (await _post(client, runner, fid, "web/generate", headers=VIEWER)).status_code == 403
    assert (await _post(client, runner, fid, "web/revise", {"feedback": ""})).status_code == 422
    assert (await _post(client, runner, fid, "tablet/generate")).status_code == 422
    r = await client.get(f"/api/features/{fid}/designs/mobile/approved", headers=PM)
    assert r.status_code == 404
