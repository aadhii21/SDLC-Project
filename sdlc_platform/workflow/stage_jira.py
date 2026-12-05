"""Stage 2 -- Jira plan (editable preview) -> approval -> idempotent creation."""
from ai_agents.llm import get_llm
from ai_agents.llm.skills import load_skill
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import Feature
from sdlc_platform.schemas.jira_plan import JiraPlan, normalize_plan
from sdlc_platform.schemas.prd import PRDDocument, prd_to_text
from sdlc_platform.services import context as context_service
from sdlc_platform.services import jira_service
from sdlc_platform.services.errors import ValidationFailedError
from sdlc_platform.workflow.common import approved_content, current, revision_block
from sdlc_platform.workflow.stage_base import GenerationOutput, RevisionRequest, StageActionFailed, StageContext

_IMPACT_TEAMS = {"frontend": "frontend", "android": "android", "ios": "ios"}


def consistency_warnings(plan: JiraPlan, prd: PRDDocument) -> list[str]:
    """Flag tasks for layers the approved PRD says are unaffected, and
    affected layers without a task. Advisory -- shown to the reviewer."""
    warnings = []
    teams = {t.team for t in plan.tasks}
    for layer, team in _IMPACT_TEAMS.items():
        impacted = bool(getattr(prd.impact, layer))
        if team in teams and not impacted and not (team in ("android", "ios") and "mobile" in teams):
            warnings.append(f"task for '{team}' but PRD impact.{layer} is empty")
        if impacted and team not in teams and not (team in ("android", "ios") and "mobile" in teams):
            warnings.append(f"PRD impact.{layer} is non-empty but no '{team}' task exists")
    backend_impact = prd.impact.backend or prd.impact.api or prd.impact.database
    if backend_impact and not teams & {"backend", "data"}:
        warnings.append("PRD has backend/API/database impact but no backend task exists")
    return warnings


async def _run(ctx: StageContext, revision: RevisionRequest | None) -> GenerationOutput:
    with session_scope() as session:
        feature = session.get(Feature, ctx.feature_id)
        prd = PRDDocument.model_validate(approved_content(session, ctx.feature_id, "prd"))
        pack = context_service.build_context(session, feature, "jira", extra_query=prd.summary, k_app=5, k_hist=5)
        _, version = current(session, ctx.feature_id, "jira")
        previous = JiraPlan.model_validate(version.content) if version else None
        feature_key = feature.key

    instructions = load_skill("jira_task_generation")
    prompt = f"APPROVED PRD ({feature_key}):\n{prd_to_text(prd)}\n\n{pack.prompt()}"
    if revision and previous:
        instructions += "\n\n" + load_skill("approval_revision")
        prompt += "\n\n" + revision_block(previous.model_dump(), revision.feedback, revision.manual_edits, revision.mode)
    plan = await get_llm().generate(instructions=instructions, prompt=prompt, output_type=JiraPlan, agent_name="Jira Planner")
    plan = normalize_plan(plan, previous)
    warnings = consistency_warnings(plan, prd)
    summary = "Initial plan" if not revision else "Revised plan"
    return GenerationOutput(
        content=plan.model_dump(), change_summary=summary,
        generation_context={**pack.trace(), "consistency_warnings": warnings, "op_key": ctx.op_key},
    )


async def generate(ctx: StageContext) -> GenerationOutput:
    return await _run(ctx, None)


async def revise(ctx: StageContext, revision: RevisionRequest) -> GenerationOutput:
    return await _run(ctx, revision)


def validate(content: dict) -> dict:
    """Manual edits: schema-validate and keep item keys stable."""
    try:
        plan = JiraPlan.model_validate(content)
    except Exception as error:
        raise ValidationFailedError(f"Jira plan invalid: {error}") from error
    if not plan.epic.title.strip():
        raise ValidationFailedError("epic title is required")
    if any(not t.title.strip() for t in plan.tasks):
        raise ValidationFailedError("every task needs a title")
    return normalize_plan(plan).model_dump()


async def on_approved(ctx: StageContext, approved_version_id: str) -> str:
    with session_scope() as session:
        feature = session.get(Feature, ctx.feature_id)
        prd_reference = f"{feature.key} PRD (platform)"
    result = await jira_service.create_issues(ctx.feature_id, approved_version_id, prd_reference, actor="workflow")
    if not result.success:
        failures = "; ".join(f"{f['summary']}: {f['error']}" for f in result.failed[:5])
        raise StageActionFailed(f"{len(result.failed)} Jira issue(s) failed -- {failures}")
    return f"Jira: {len(result.created)} created, {len(result.reused)} already existed"
