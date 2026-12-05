"""Ordered stage registry -- the workflow configuration.

Milestone 1: PRD -> Jira -> Design (Web and Mobile, independent lanes).
Later stages (frontend/backend/Flutter development, QA test generation, code
review) are appended here; the graph, approval engine, API and UI are all
driven from this list.

Lanes: stages in the same lane run in order. The "main" lane is PRD -> Jira.
Once Jira is approved it starts the two design lanes, which run, pause for
review, get revised and get approved independently of each other.
"""
from typing import Dict, List, Optional

from sdlc_platform.workflow import stage_design, stage_jira, stage_prd
from sdlc_platform.workflow.stage_base import StageDefinition

# design_type -> stage key
DESIGN_STAGES: Dict[str, str] = {"web": "design_web", "mobile": "design_mobile"}


def _design_stage(design_type: str, title: str) -> StageDefinition:
    track = stage_design.DesignTrack(design_type)
    return StageDefinition(
        key=DESIGN_STAGES[design_type], title=title, artifact_kind="design_spec",
        reviewer_roles=frozenset({"pm", "designer"}),
        generate=track.generate, revise=track.revise, validate=track.validate,
        after_version_saved=stage_design.render_version,
        approval_precondition=stage_design.approval_precondition,
        lane=DESIGN_STAGES[design_type], retain_approval=True,
    )


STAGES: List[StageDefinition] = [
    StageDefinition(
        key="prd", title="Product Requirements", artifact_kind="prd_document",
        reviewer_roles=frozenset({"pm"}),
        generate=stage_prd.generate, revise=stage_prd.revise, validate=stage_prd.validate,
    ),
    StageDefinition(
        key="jira", title="Jira Epic & Tasks", artifact_kind="jira_plan",
        reviewer_roles=frozenset({"pm", "tech_lead"}),
        generate=stage_jira.generate, revise=stage_jira.revise, validate=stage_jira.validate,
        on_approved=stage_jira.on_approved,
        then_start=tuple(DESIGN_STAGES.values()),
    ),
    _design_stage("web", "Web Design"),
    _design_stage("mobile", "Mobile Design"),
]

BY_KEY: Dict[str, StageDefinition] = {s.key: s for s in STAGES}


def stage(key: str) -> StageDefinition:
    try:
        return BY_KEY[key]
    except KeyError:
        raise KeyError(f"unknown stage '{key}'") from None


def lane_of(key: str) -> str:
    return stage(key).lane


def lane_stages(lane: str) -> List[StageDefinition]:
    return [s for s in STAGES if s.lane == lane]


def lanes() -> List[str]:
    return list(dict.fromkeys(s.lane for s in STAGES))


def next_stage(key: str) -> Optional[StageDefinition]:
    """Next stage in the same lane (None = the lane ends here)."""
    in_lane = lane_stages(lane_of(key))
    index = [s.key for s in in_lane].index(key)
    return in_lane[index + 1] if index + 1 < len(in_lane) else None


def stage_index(key: str) -> int:
    return [s.key for s in STAGES].index(key)


def design_stage(design_type: str) -> str:
    from sdlc_platform.services.errors import NotFoundError
    try:
        return DESIGN_STAGES[design_type]
    except KeyError:
        raise NotFoundError(f"unknown design type '{design_type}' (expected one of {sorted(DESIGN_STAGES)})") from None
