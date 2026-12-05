"""Stage 1 -- PRD generation, evaluation and revision."""
import logging

from ai_agents.llm import get_llm
from ai_agents.llm.skills import load_skill
from ai_agents.schemas.evaluation_schema import PRDEvaluation
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import Application, Feature
from sdlc_platform.schemas.prd import PRDDocument
from sdlc_platform.services import context as context_service
from sdlc_platform.services.errors import ValidationFailedError
from sdlc_platform.workflow.common import current, feature_brief, revision_block
from sdlc_platform.workflow.stage_base import GenerationOutput, RevisionRequest, StageContext

logger = logging.getLogger(__name__)
NON_KNOWLEDGE_REFS = {"feature_request", "business_context", "attachment"}


async def _context(feature_id: str):
    with session_scope() as session:
        feature = session.get(Feature, feature_id)
        app = session.get(Application, feature.application_id) if feature.application_id else None
        pack = context_service.build_context(session, feature, "prd")
        brief = feature_brief(session, feature)
        app_config = app.config if app else None
    pack.repository_notes = await context_service.repository_notes(app_config)
    return brief, pack


def enforce_evidence(prd: PRDDocument, valid_refs: set[str]) -> tuple[PRDDocument, list[str]]:
    """A claim marked 'evidence' must cite a retrieved item or the request
    itself. Anything else is downgraded to 'assumption' -- the model cannot
    launder an invented rule into a fact."""
    downgraded = []

    def check(item):
        refs = [r for r in item.source_refs if r in valid_refs or r in NON_KNOWLEDGE_REFS]
        if item.basis == "evidence" and not refs:
            downgraded.append(item.text[:200])
            return item.model_copy(update={"basis": "assumption", "source_refs": refs})
        return item.model_copy(update={"source_refs": refs})

    prd = prd.model_copy(update={
        "business_rules": [check(s) for s in prd.business_rules],
        "functional_requirements": [check(r) for r in prd.functional_requirements],
        "non_functional_requirements": [check(r) for r in prd.non_functional_requirements],
        "evidence_used": [e for e in prd.evidence_used if e.ref in valid_refs],
    })
    return prd, downgraded


async def _evaluate(brief: str, prd: PRDDocument):
    try:
        evaluation = await get_llm().generate(
            instructions=load_skill("business_rule_validation"),
            prompt=f"FEATURE REQUEST:\n{brief}\n\nPRD TO EVALUATE:\n{prd.model_dump_json()}",
            output_type=PRDEvaluation, tier="light", agent_name="PRD Evaluator",
        )
        return evaluation.model_dump()
    except Exception as error:  # evaluation is advisory -- never blocks the draft
        logger.warning("PRD evaluation skipped: %s", error)
        return {"skipped": True, "reason": str(error)[:300]}


async def _run(ctx: StageContext, revision: RevisionRequest | None) -> GenerationOutput:
    brief, pack = await _context(ctx.feature_id)
    instructions = load_skill("prd_generation")
    prompt = f"{brief}\n\n{pack.prompt()}"
    if revision:
        with session_scope() as session:
            _, version = current(session, ctx.feature_id, "prd")
            previous = version.content
        instructions += "\n\n" + load_skill("approval_revision")
        prompt += "\n\n" + revision_block(previous, revision.feedback, revision.manual_edits, revision.mode)
    prd = await get_llm().generate(instructions=instructions, prompt=prompt, output_type=PRDDocument, agent_name="PRD Agent")
    prd, downgraded = enforce_evidence(prd, {i.ref for i in pack.items})
    evaluation = await _evaluate(brief, prd)
    trace = {**pack.trace(), "downgraded_to_assumption": downgraded, "op_key": ctx.op_key}
    if revision:
        trace["revision"] = {"mode": revision.mode, "feedback": revision.feedback, "manual_edits": revision.manual_edits}
    summary = "Initial draft" if not revision else {"regenerate": "Regenerated", "upstream_changed": "Updated for upstream change"}.get(
        revision.mode, "Revised from reviewer feedback")
    return GenerationOutput(content=prd.model_dump(), change_summary=summary, generation_context=trace, evaluation=evaluation)


async def generate(ctx: StageContext) -> GenerationOutput:
    return await _run(ctx, None)


async def revise(ctx: StageContext, revision: RevisionRequest) -> GenerationOutput:
    return await _run(ctx, revision)


def validate(content: dict) -> dict:
    try:
        return PRDDocument.model_validate(content).model_dump()
    except Exception as error:
        raise ValidationFailedError(f"PRD content invalid: {error}") from error
