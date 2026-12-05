"""Stage 3 -- Design agent: approved PRD + Jira plan -> validated design spec ->
editable Figma frames (Figma MCP) -> human review -> approval.

Two independent design types share this implementation:
  * web    -> stage "design_web",    desktop + tablet frames
  * mobile -> stage "design_mobile", mobile frames
Each type has its own artifact (versions, approvals, feedback) and its own
workflow lane, so web feedback never reaches mobile generation and vice versa.

Pipeline: requirement analysis -> screen/component identification ->
design-system retrieval -> spec generation -> validation (+1 repair) ->
evaluation -> store version -> render in Figma -> review.
"""
import logging
from datetime import timedelta
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from ai_agents.llm import get_llm
from ai_agents.llm.skills import load_skill
from ai_agents.schemas.design_schema import DesignSpecification, FrameSpec, validate_design_spec
from ai_agents.schemas.evaluation_schema import DesignEvaluation
from integrations.figma.mcp.client import FigmaMCPNotAuthorizedError, FigmaMCPUnavailableError
from integrations.figma.render_plan.compiler import compile_design
from integrations.figma.service import FigmaNotConfiguredError, get_figma_service
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import Artifact, ArtifactVersion, Feature, FigmaReference, utcnow
from sdlc_platform.schemas.jira_plan import JiraPlan
from sdlc_platform.schemas.prd import PRDDocument, prd_to_text
from sdlc_platform.services import context as context_service
from sdlc_platform.services.errors import ValidationFailedError
from sdlc_platform.services.logs import log_event
from sdlc_platform.workflow.common import approved_content, current, revision_block
from sdlc_platform.workflow.stage_base import GenerationOutput, RevisionRequest, StageContext

logger = logging.getLogger(__name__)

# design_type -> (stage key, breakpoints the type renders, prompt guidance)
DESIGN_TYPES: Dict[str, Tuple[str, Tuple[str, ...], str]] = {
    "web": ("design_web", ("desktop", "tablet"),
            "DESIGN TYPE: WEB. Produce the responsive WEB experience only: frames for desktop (1440x1024) and "
            "tablet (834x1194). Do not produce mobile-app frames; mobile is designed separately."),
    "mobile": ("design_mobile", ("mobile",),
               "DESIGN TYPE: MOBILE. Produce the native MOBILE app experience only: one mobile frame (390x844) per "
               "screen, touch-first layout, bottom-anchored primary actions. Web is designed separately."),
}
STAGE_TYPES = {stage: design_type for design_type, (stage, _, _) in DESIGN_TYPES.items()}
DEFAULT_SIZES = {"desktop": (1440, 1024), "tablet": (834, 1194), "mobile": (390, 844)}
# A render claimed longer ago than this is treated as abandoned (crash) and may be retried.
RENDER_CLAIM_TIMEOUT = timedelta(minutes=10)


def design_type_of(stage: str) -> str:
    return STAGE_TYPES[stage]


def constrain_frames(spec: DesignSpecification, design_type: str) -> DesignSpecification:
    """Enforce the design type's breakpoints in code, not only in the prompt."""
    allowed = DESIGN_TYPES[design_type][1]
    screens = []
    for screen in spec.screens:
        frames = [f for f in screen.frames if f.breakpoint in allowed]
        if not frames:
            frames = [FrameSpec(breakpoint=bp, width=DEFAULT_SIZES[bp][0], height=DEFAULT_SIZES[bp][1]) for bp in allowed]
        screens.append(screen.model_copy(update={"frames": frames}))
    return spec.model_copy(update={"screens": screens})


class ScreenIdentification(BaseModel):
    name: str
    page: str
    purpose: str
    status: Literal["new", "modified", "unchanged"] = "new"
    acceptance_criteria: List[str] = Field(default_factory=list)


class ComponentIdentification(BaseModel):
    name: str
    existing_component: str = Field(default="", description="Exact design-system component name if one fits, else empty")
    reason: str = ""


class DesignAnalysis(BaseModel):
    user_journeys: List[str] = Field(default_factory=list)
    screens: List[ScreenIdentification] = Field(default_factory=list)
    components: List[ComponentIdentification] = Field(default_factory=list)
    platforms: List[Literal["desktop", "tablet", "mobile"]] = Field(default_factory=lambda: ["desktop", "tablet", "mobile"])
    missing_requirements: List[str] = Field(default_factory=list)
    ambiguities: List[str] = Field(default_factory=list)


def spec_problems(spec: DesignSpecification) -> List[str]:
    """Semantic validation + a dry-run compile, so nothing that would fail in
    Figma ever reaches it."""
    problems = validate_design_spec(spec)
    if not problems:
        try:
            compile_design(spec, "validation")
        except Exception as error:
            problems.append(f"render compile failed: {error}")
    return problems


async def _design_system_prompt() -> tuple[str, dict]:
    service = get_figma_service()
    try:
        ds = await service.design_system_context()
    except (FigmaMCPNotAuthorizedError, FigmaMCPUnavailableError) as error:
        return (f"DESIGN SYSTEM: Figma unavailable ({error}). Use design-system knowledge below if present, else propose tokens.",
                {"source": "unavailable", "error": str(error)})
    return ds.as_prompt(), {"source": ds.source, "files": ds.file_keys, "components": len(ds.components),
                            "colors": len(ds.colors), "errors": ds.errors}


async def _run(ctx: StageContext, revision: Optional[RevisionRequest], design_type: str) -> GenerationOutput:
    stage, _, type_guidance = DESIGN_TYPES[design_type]
    with session_scope() as session:
        feature = session.get(Feature, ctx.feature_id)
        prd = PRDDocument.model_validate(approved_content(session, ctx.feature_id, "prd"))
        plan = JiraPlan.model_validate(approved_content(session, ctx.feature_id, "jira"))
        pack = context_service.build_context(session, feature, "design", extra_query=prd.summary, k_app=6, k_hist=6)
        _, version = current(session, ctx.feature_id, stage)  # this design type only
        previous = DesignSpecification.model_validate(version.content) if version else None

    ds_prompt, ds_trace = await _design_system_prompt()
    tasks = "\n".join(f"- [{t.team}] {t.title}" for t in plan.tasks)
    base_prompt = (f"{type_guidance}\n\nAPPROVED PRD:\n{prd_to_text(prd)}\n\nAPPROVED JIRA TASKS:\n{tasks}\n\n"
                   f"{ds_prompt}\n\n{pack.prompt()}")
    llm = get_llm()

    analysis = await llm.generate(instructions=load_skill("figma_design_analysis"), prompt=base_prompt,
                                  output_type=DesignAnalysis, agent_name="Design Analyst")
    analysis_text = analysis.model_dump_json(indent=1)

    instructions = load_skill("design_specification")
    prompt = f"{base_prompt}\n\nDESIGN ANALYSIS (screens/components to produce):\n{analysis_text}"
    targets = revision.target_screens if revision else []
    if revision and previous:
        instructions += "\n\n" + load_skill("approval_revision")
        prompt += "\n\n" + revision_block(previous.model_dump(), revision.feedback, revision.manual_edits, revision.mode)
        if targets:
            prompt += "\n\nTARGET SCREENS (regenerate only these): " + ", ".join(targets)

    spec = await llm.generate(instructions=instructions, prompt=prompt, output_type=DesignSpecification, agent_name="Design Agent")
    spec = constrain_frames(spec, design_type)
    problems = spec_problems(spec)
    repaired = False
    if problems:
        repaired = True
        spec = await llm.generate(
            instructions=instructions,
            prompt=f"{prompt}\n\nYOUR PREVIOUS OUTPUT FAILED VALIDATION. Fix exactly these problems and return the full spec:\n"
                   + "\n".join(f"- {p}" for p in problems) + f"\n\nPREVIOUS OUTPUT:\n{spec.model_dump_json()}",
            output_type=DesignSpecification, agent_name="Design Agent (repair)")
        spec = constrain_frames(spec, design_type)
        problems = spec_problems(spec)
        if problems:
            raise ValidationFailedError("design spec invalid after repair: " + "; ".join(problems[:10]))

    if targets and previous:  # enforce targeted regeneration in code, not just in the prompt
        regenerated = {s.screen_name: s for s in spec.screens}
        merged = []
        for screen in previous.screens:
            if screen.screen_name in targets and screen.screen_name in regenerated:
                merged.append(regenerated[screen.screen_name].model_copy(update={"status": "modified"}))
            else:
                merged.append(screen.model_copy(update={"status": "unchanged"}))
        merged += [s for name, s in regenerated.items() if name in targets and name not in {m.screen_name for m in merged}]
        spec = previous.model_copy(update={"screens": merged})
        problems = spec_problems(spec)
        if problems:
            raise ValidationFailedError("merged design spec invalid: " + "; ".join(problems[:10]))

    spec = spec.model_copy(update={
        "missing_requirements": sorted(set(spec.missing_requirements + analysis.missing_requirements)),
        "ambiguities": sorted(set(spec.ambiguities + analysis.ambiguities)),
    })
    evaluation = await _evaluate(prd, spec)
    label = design_type.capitalize()
    summary = f"Initial {label.lower()} design" if not revision else (
        f"Regenerated screens: {', '.join(targets)}" if targets else f"Revised {label.lower()} design")
    trace = {**pack.trace(), "design_type": design_type, "design_system": ds_trace, "analysis": analysis.model_dump(),
             "repaired": repaired, "target_screens": targets, "op_key": ctx.op_key}
    if revision:
        trace["revision"] = {"mode": revision.mode, "feedback": revision.feedback, "manual_edits": revision.manual_edits}
    return GenerationOutput(content=spec.model_dump(), change_summary=summary, evaluation=evaluation, generation_context=trace)


async def _evaluate(prd: PRDDocument, spec: DesignSpecification) -> dict:
    try:
        result = await get_llm().generate(
            instructions=load_skill("design_evaluation"),
            prompt=f"PRD (for coverage checking):\n{prd.model_dump_json()}\n\nDESIGN TO EVALUATE:\n{spec.model_dump_json()}",
            output_type=DesignEvaluation, tier="light", agent_name="Design Evaluator")
        return result.model_dump()
    except Exception as error:
        logger.warning("Design evaluation skipped: %s", error)
        return {"skipped": True, "reason": str(error)[:300]}


class DesignTrack:
    """Stage callables bound to one design type -- the generic node factories
    in graph.py call these exactly like any other stage."""

    def __init__(self, design_type: str):
        if design_type not in DESIGN_TYPES:
            raise ValueError(f"unknown design type {design_type}")
        self.design_type = design_type

    async def generate(self, ctx: StageContext) -> GenerationOutput:
        return await _run(ctx, None, self.design_type)

    async def revise(self, ctx: StageContext, revision: RevisionRequest) -> GenerationOutput:
        return await _run(ctx, revision, self.design_type)

    def validate(self, content: dict) -> dict:
        try:
            spec = DesignSpecification.model_validate(content)
        except Exception as error:
            raise ValidationFailedError(f"design spec invalid: {error}") from error
        spec = constrain_frames(spec, self.design_type)
        problems = spec_problems(spec)
        if problems:
            raise ValidationFailedError("; ".join(problems[:10]))
        return spec.model_dump()


# --- Figma rendering (idempotent per version) ---------------------------------------

def _previous_file_key(session: Session, feature_id: str) -> Optional[str]:
    """All design types and versions of a feature go to the same Figma file."""
    ref = session.scalar(select(FigmaReference).where(FigmaReference.feature_id == feature_id,
                                                      FigmaReference.status == "completed", FigmaReference.file_key.isnot(None))
                         .order_by(FigmaReference.created_at.desc()).limit(1))
    return ref.file_key if ref else None


def _claim_render(session: Session, ref_id: str) -> bool:
    """Atomically mark a reference as rendering. Fails if another render of
    the same version is already in progress, so concurrent retries can never
    build the same page twice. A claim older than RENDER_CLAIM_TIMEOUT is
    considered abandoned."""
    stale = utcnow() - RENDER_CLAIM_TIMEOUT
    result = session.execute(
        update(FigmaReference)
        .where(FigmaReference.id == ref_id, FigmaReference.status != "completed",
               or_(FigmaReference.status != "rendering", FigmaReference.updated_at < stale))
        .values(status="rendering", error=None, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def _set_ref(version_id: str, **values) -> None:
    with session_scope() as session:
        ref = session.scalar(select(FigmaReference).where(FigmaReference.artifact_version_id == version_id))
        for key, value in values.items():
            setattr(ref, key, value)


async def render_version(feature_id: str, version_id: str) -> None:
    """Render one design version on its own Figma page and record the genuine
    result. Safe to call repeatedly: completed versions are never touched
    again; a retry of an unfinished version rebuilds frames on that version's
    own page (never a page of another version)."""
    with session_scope() as session:
        version = session.get(ArtifactVersion, version_id)
        artifact = session.get(Artifact, version.artifact_id)
        design_type = design_type_of(artifact.stage)
        ref = session.scalar(select(FigmaReference).where(FigmaReference.artifact_version_id == version_id))
        if ref and ref.status == "completed":
            return
        if ref is None:
            ref = FigmaReference(feature_id=feature_id, artifact_version_id=version_id, design_type=design_type,
                                 status="pending")
            session.add(ref)
            session.flush()
        if not _claim_render(session, ref.id):
            logger.info("Render of %s skipped: already rendering or completed", version_id)
            return
        feature = session.get(Feature, feature_id)
        spec = DesignSpecification.model_validate(version.content)
        existing_file = ref.file_key or _previous_file_key(session, feature_id)
        feature_key, feature_title, number = feature.key, feature.title, version.version_number
        log_event(session, feature_id, "figma.render_started",
                  f"Rendering {design_type} design v{number} in Figma", stage=artifact.stage)
        stage = artifact.stage

    service = get_figma_service()
    try:
        ds = await service.design_system_context()
        result = await service.render(spec, feature_key=feature_key, feature_title=feature_title, version_number=number,
                                      design_type=design_type, components=ds.components, existing_file_key=existing_file)
        verified = await service.verify(result.file_key, result.page_node_id)
    except (FigmaNotConfiguredError, FigmaMCPNotAuthorizedError) as error:
        _set_ref(version_id, status="not_configured", error=str(error))
        with session_scope() as session:
            log_event(session, feature_id, "figma.not_configured", f"Figma render skipped: {error}", stage=stage, level="warning")
        return
    except Exception as error:
        _set_ref(version_id, status="failed", error=str(error)[:2000])
        with session_scope() as session:
            log_event(session, feature_id, "figma.render_failed", f"Figma render failed: {error}", stage=stage, level="error")
        return

    _set_ref(version_id, status="completed", file_key=result.file_key, file_url=result.file_url,
             page_url=result.page_url, page_node_id=result.page_node_id, page_name=result.page_name,
             frames=result.frames, screens=result.built_screens, warnings=result.warnings, verified=verified,
             notes=result.notes, error=None)
    with session_scope() as session:
        log_event(session, feature_id, "figma.rendered",
                  f"{design_type.capitalize()} v{number}: Figma page '{result.page_name}' created "
                  f"({len(result.frames)} frames, verified={verified})",
                  stage=stage, data={"page_url": result.page_url, "warnings": result.warnings[:20]})


def reset_interrupted_renders() -> int:
    """Startup recovery: a render that was in progress when the process died
    can't still be running -- mark it failed so it can be retried."""
    with session_scope() as session:
        result = session.execute(update(FigmaReference).where(FigmaReference.status == "rendering")
                                 .values(status="failed", error="interrupted by a restart -- retry the render")
                                 .execution_options(synchronize_session=False))
        return result.rowcount


def approval_precondition(session: Session, version: ArtifactVersion, options: dict) -> Optional[str]:
    ref = session.scalar(select(FigmaReference).where(FigmaReference.artifact_version_id == version.id))
    if ref and ref.status == "completed":
        return None
    if options.get("allow_spec_only") and (ref is None or ref.status in ("not_configured", "failed")):
        return None  # reviewer explicitly approves the spec without a Figma render; recorded on the approval
    state = ref.status if ref else "not started"
    return f"Figma render for this version is '{state}'. Retry the render, or approve the spec only (allow_spec_only)."
