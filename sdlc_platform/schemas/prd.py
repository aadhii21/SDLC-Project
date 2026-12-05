"""PRD document schema for the web workflow.

Every requirement/rule carries a `basis` so reviewers can tell retrieved
evidence from model assumptions and unknowns ("do not invent business rules").
`source_refs` cite knowledge-document ids or "feature_request" / "business_context".
"""
from typing import List, Literal

from pydantic import BaseModel, Field

Basis = Literal["evidence", "assumption", "unknown"]


class Statement(BaseModel):
    text: str
    basis: Basis = Field(description="evidence = backed by retrieved knowledge or the request; assumption = inferred; unknown = needs confirmation")
    source_refs: List[str] = Field(default_factory=list, description="Knowledge ids like K3, or 'feature_request'")


class Requirement(BaseModel):
    id: str = Field(description="Stable id like FR-1 / NFR-1")
    text: str
    priority: Literal["must", "should", "could"] = "must"
    basis: Basis = "evidence"
    source_refs: List[str] = Field(default_factory=list)


class Persona(BaseModel):
    name: str
    description: str
    goals: List[str] = Field(default_factory=list)


class UserJourney(BaseModel):
    name: str
    persona: str
    steps: List[str] = Field(default_factory=list)


class ImpactAnalysis(BaseModel):
    api: List[str] = Field(default_factory=list)
    database: List[str] = Field(default_factory=list)
    frontend: List[str] = Field(default_factory=list)
    backend: List[str] = Field(default_factory=list)
    android: List[str] = Field(default_factory=list, description="Flutter Android impact; empty if not applicable")
    ios: List[str] = Field(default_factory=list, description="Flutter iOS impact; empty if not applicable")


class Dependency(BaseModel):
    name: str
    type: Literal["feature", "service", "team", "external", "regulatory"] = "feature"
    description: str = ""


class EvidenceUsed(BaseModel):
    ref: str = Field(description="Knowledge id as given in the context, e.g. K2")
    title: str
    how_used: str


class PRDDocument(BaseModel):
    title: str
    summary: str
    problem_statement: str
    business_objective: str
    scope: List[str] = Field(default_factory=list)
    out_of_scope: List[str] = Field(default_factory=list)
    personas: List[Persona] = Field(default_factory=list)
    user_journeys: List[UserJourney] = Field(default_factory=list)
    functional_requirements: List[Requirement] = Field(default_factory=list)
    non_functional_requirements: List[Requirement] = Field(default_factory=list)
    business_rules: List[Statement] = Field(default_factory=list)
    acceptance_criteria: List[str] = Field(default_factory=list)
    positive_scenarios: List[str] = Field(default_factory=list)
    negative_scenarios: List[str] = Field(default_factory=list)
    edge_cases: List[str] = Field(default_factory=list)
    impact: ImpactAnalysis = Field(default_factory=ImpactAnalysis)
    dependencies: List[Dependency] = Field(default_factory=list)
    assumptions: List[str] = Field(default_factory=list)
    risks: List[str] = Field(default_factory=list)
    open_questions: List[str] = Field(default_factory=list)
    evidence_used: List[EvidenceUsed] = Field(default_factory=list)


def prd_to_text(prd: PRDDocument) -> str:
    """Readable rendering for downstream prompts / Jira descriptions."""
    def bullets(items):
        return "\n".join(f"- {i}" for i in items) or "- (none)"

    lines = [
        f"# {prd.title}", prd.summary, "",
        "## Problem", prd.problem_statement, "",
        "## Business objective", prd.business_objective, "",
        "## Scope", bullets(prd.scope), "",
        "## Out of scope", bullets(prd.out_of_scope), "",
        "## Functional requirements",
        bullets(f"{r.id} [{r.priority}] {r.text}" for r in prd.functional_requirements), "",
        "## Non-functional requirements",
        bullets(f"{r.id} [{r.priority}] {r.text}" for r in prd.non_functional_requirements), "",
        "## Business rules", bullets(f"{s.text} ({s.basis})" for s in prd.business_rules), "",
        "## Acceptance criteria", bullets(prd.acceptance_criteria), "",
        "## Impact",
        f"API: {'; '.join(prd.impact.api) or 'none'}",
        f"Database: {'; '.join(prd.impact.database) or 'none'}",
        f"Frontend: {'; '.join(prd.impact.frontend) or 'none'}",
        f"Backend: {'; '.join(prd.impact.backend) or 'none'}",
        f"Android: {'; '.join(prd.impact.android) or 'none'}",
        f"iOS: {'; '.join(prd.impact.ios) or 'none'}", "",
        "## Dependencies", bullets(f"{d.name} ({d.type}) {d.description}" for d in prd.dependencies), "",
        "## Edge cases", bullets(prd.edge_cases), "",
        "## Open questions", bullets(prd.open_questions),
    ]
    return "\n".join(lines)
