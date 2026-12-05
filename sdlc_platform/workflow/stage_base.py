"""Contract every workflow stage implements. Adding a stage (frontend dev,
backend dev, Flutter, QA test generation, code review) = implementing this
and registering it in registry.py -- the graph, approval engine, API and UI
pick it up without changes."""
from dataclasses import dataclass, field
from typing import Awaitable, Callable, FrozenSet, List, Optional, Tuple

from sqlalchemy.orm import Session

from sdlc_platform.db.models import ArtifactVersion


@dataclass
class StageContext:
    feature_id: str
    run_id: str
    stage: str
    op_key: str  # idempotency key for this node execution (run + step)


@dataclass
class RevisionRequest:
    mode: str  # changes_requested | regenerate | upstream_changed
    feedback: List[str] = field(default_factory=list)
    manual_edits: List[str] = field(default_factory=list)
    target_screens: List[str] = field(default_factory=list)


@dataclass
class GenerationOutput:
    content: dict
    change_summary: str
    generation_context: dict = field(default_factory=dict)
    evaluation: Optional[dict] = None


class StageActionFailed(RuntimeError):
    """Post-approval action (e.g. Jira creation) failed; retry is safe."""


@dataclass(frozen=True)
class StageDefinition:
    key: str
    title: str
    artifact_kind: str
    reviewer_roles: FrozenSet[str]
    generate: Callable[[StageContext], Awaitable[GenerationOutput]]
    revise: Callable[[StageContext, RevisionRequest], Awaitable[GenerationOutput]]
    # Normalises + validates manually edited content (raises ValidationFailedError).
    validate: Callable[[dict], dict]
    # Runs after a version is stored (e.g. render in Figma). Must be idempotent per version.
    after_version_saved: Optional[Callable[[str, str], Awaitable[None]]] = None
    # Returns a reason string if the version cannot be approved yet.
    approval_precondition: Optional[Callable[[Session, ArtifactVersion, dict], Optional[str]]] = None
    # Runs once approved (e.g. create Jira issues). Raise StageActionFailed to pause for retry.
    on_approved: Optional[Callable[[StageContext, str], Awaitable[str]]] = None
    # Independent workflow lane. Stages in one lane run in order; different
    # lanes (e.g. web and mobile design) run, pause and get approved independently.
    lane: str = "main"
    # Stages (first stage of other lanes) to start once this stage is approved
    # and it is the last stage of its lane.
    then_start: Tuple[str, ...] = ()
    # True: a new version does NOT clear the latest approved version -- the
    # approved reference only moves when a reviewer approves a newer version.
    retain_approval: bool = False
