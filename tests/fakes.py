"""Deterministic stand-ins for the three external systems (LLM, Jira HTTP,
Figma MCP transport). Everything else in the tests is the real code."""
import json
import re
import uuid
from typing import Dict, List, Optional

from ai_agents.schemas.design_schema import (
    ColorToken,
    DesignSpecification,
    DesignTokens,
    FrameSpec,
    Interaction,
    ScreenDesign,
    TypographyToken,
    UIElement,
)
from ai_agents.schemas.evaluation_schema import DesignEvaluation, PRDEvaluation
from integrations.figma.mcp.client import FigmaMCPError
from sdlc_platform.schemas.jira_plan import JiraEpicItem, JiraPlan, JiraTaskItem
from sdlc_platform.schemas.prd import ImpactAnalysis, PRDDocument, Requirement, Statement
from sdlc_platform.workflow.stage_design import DesignAnalysis, ScreenIdentification

CURRENT_MARKER = "CURRENT VERSION (what the reviewer last saw; includes their manual edits):\n"


def _previous(prompt: str) -> Optional[dict]:
    start = prompt.find(CURRENT_MARKER)
    if start == -1:
        return None
    return json.JSONDecoder().raw_decode(prompt[start + len(CURRENT_MARKER):])[0]


def _feedback(prompt: str) -> List[str]:
    block = prompt.split("REVIEWER FEEDBACK:\n", 1)
    if len(block) < 2:
        return []
    return [line[2:] for line in block[1].splitlines() if line.startswith("- ") and line != "- (none)"]


def design_spec(feature: str = "SIP Pause", purpose_suffix: str = "") -> DesignSpecification:
    def screen(name: str, purpose: str) -> ScreenDesign:
        return ScreenDesign(
            screen_name=name, purpose=purpose + purpose_suffix, layout="single column", page="SIP",
            frames=[FrameSpec(breakpoint="desktop", width=1440, height=1024), FrameSpec(breakpoint="mobile", width=390, height=844)],
            elements=[
                UIElement(id="header", element_type="container", name="Header", layout="horizontal"),
                UIElement(id="title", parent_id="header", element_type="text", name="Title", text=name, typography="heading-1"),
                UIElement(id="card", element_type="card", name="Details", text="SIP details"),
                UIElement(id="amount", parent_id="card", element_type="input", name="Pause months", text="Months",
                          states=["placeholder: 1-3"]),
                UIElement(id="banner", element_type="image", name="Banner", hidden_on=["mobile"]),
                UIElement(id="cta", element_type="button", name="Confirm", text="Pause SIP", variant="primary"),
            ],
            interactions=[Interaction(element_id="cta", action="submit pause", target_screen="Pause Confirmation")]
            if name == "Pause SIP" else [],
        )

    return DesignSpecification(
        feature_name=feature, design_summary="Pause an active SIP for 1-3 months",
        tokens=DesignTokens(source="proposed", colors=[ColorToken(name="primary", hex="#1A56DB")],
                            typography=[TypographyToken(name="heading-1", font_size=28, font_weight="Bold"),
                                        TypographyToken(name="body", font_size=14)]),
        screens=[screen("Pause SIP", "Choose pause duration"), screen("Pause Confirmation", "Confirm the pause")],
    )


class FakeLLM:
    name = "fake"

    def __init__(self) -> None:
        self.calls: List[dict] = []
        # Prompt markers (e.g. "DESIGN TYPE: WEB") whose generation should fail -- simulates an LLM outage.
        self.fail_when: set = set()

    async def generate(self, *, instructions, prompt, output_type, tier="default", agent_name="SDLC Agent"):
        self.calls.append({"agent": agent_name, "prompt": prompt, "instructions": instructions, "type": output_type.__name__})
        if any(marker in prompt for marker in self.fail_when):
            raise RuntimeError("simulated LLM outage")
        previous, feedback = _previous(prompt), _feedback(prompt)
        if output_type is PRDDocument:
            if previous:
                prd = PRDDocument.model_validate(previous)
                return prd.model_copy(update={"open_questions": prd.open_questions + [f"Addressed: {f}" for f in feedback]})
            ref = (re.findall(r"\[(K\d+)\]", prompt) or ["K999"])[0]
            return PRDDocument(
                title="SIP Pause", summary="Let investors pause a SIP", problem_statement="Investors cancel SIPs when cash is short",
                business_objective="Reduce SIP cancellations",
                functional_requirements=[Requirement(id="FR-1", text="Pause SIP for 1-3 months", source_refs=["feature_request"])],
                business_rules=[Statement(text="Retrieved cut-off rule applies", basis="evidence", source_refs=[ref]),
                                Statement(text="Invented: pause allowed twice a year", basis="evidence", source_refs=[])],
                acceptance_criteria=["Given an active SIP, when paused for 2 months, then no debit occurs for 2 months"],
                impact=ImpactAnalysis(frontend=["SIP detail screen"], backend=["pause endpoint"], android=["pause flow"]),
            )
        if output_type is JiraPlan:
            if previous:
                plan = JiraPlan.model_validate(previous)
                extra = [JiraTaskItem(title=f"Follow-up: {f}"[:80], description=f, team="qa") for f in feedback]
                return plan.model_copy(update={"tasks": plan.tasks + extra})
            return JiraPlan(epic=JiraEpicItem(title="SIP Pause", description="Epic"), tasks=[
                JiraTaskItem(title="Pause SIP UI", description="web", team="frontend", acceptance_criteria=["FR-1"]),
                JiraTaskItem(title="Pause SIP API", description="api", team="backend", priority="High"),
                JiraTaskItem(title="Pause SIP Flutter", description="mobile", team="android"),
                JiraTaskItem(title="QA plan", description="tests", team="qa"),
            ])
        if output_type is DesignAnalysis:
            return DesignAnalysis(screens=[ScreenIdentification(name="Pause SIP", page="SIP", purpose="pause")],
                                  ambiguities=["What if the mandate is already cancelled?"])
        if output_type is DesignSpecification:
            targets = re.search(r"TARGET SCREENS \(regenerate only these\): (.+)", prompt)
            if previous and targets:
                spec = DesignSpecification.model_validate(previous)
                return spec.model_copy(update={"screens": [
                    s.model_copy(update={"purpose": s.purpose + " (revised)"}) for s in spec.screens]})
            if previous:
                return DesignSpecification.model_validate(previous).model_copy(update={"design_summary": "revised: " + "; ".join(feedback)})
            return design_spec()
        if output_type is PRDEvaluation:
            return PRDEvaluation(completeness_score=80, clarity_score=80, testability_score=80, company_standard_score=80,
                                 passed=True, recommendation="ok")
        if output_type is DesignEvaluation:
            return DesignEvaluation(accessibility_score=80, consistency_score=80, completeness_score=80,
                                    prd_coverage_score=80, passed=True, recommendation="ok")
        raise AssertionError(f"FakeLLM has no response for {output_type}")


class FakeJira:
    """Replaces ai_agents.jira.client.jira_post / jira_get."""

    def __init__(self) -> None:
        self.issues: Dict[str, dict] = {}
        self.fail_summaries: set = set()
        self.create_calls = 0
        self._n = 0

    async def post(self, path: str, payload: dict):
        fields = payload["fields"]
        self.create_calls += 1
        if fields["summary"] in self.fail_summaries:
            return {"error": True, "status": 400, "response": "simulated failure"}
        self._n += 1
        key = f"FI-{self._n}"
        self.issues[key] = fields
        return {"key": key, "id": str(self._n)}

    async def get(self, path: str, params: Optional[dict] = None):
        label = re.search(r'labels = "([^"]+)"', (params or {}).get("jql", ""))
        found = [{"key": k, "fields": {"summary": f["summary"]}} for k, f in self.issues.items()
                 if label and label.group(1) in f.get("labels", [])]
        return {"issues": found}


class FakeFigmaMCP:
    """Simulates the Figma MCP transport. Records every script so tests can
    assert size limits and idempotent page handling."""

    def __init__(self, can_write: bool = True) -> None:
        self.can_write = can_write
        self.fail_frame_builds = 0  # number of upcoming frame-build calls that fail
        self.scripts: List[str] = []
        self.pages: Dict[str, str] = {}
        self._node = 10

    configured = True

    async def has_tool(self, name: str) -> bool:
        return name != "use_figma" or self.can_write

    async def list_tools(self):
        tools = {"get_metadata": {}, "create_session": {}, "search_design_system": {}}
        return {**tools, "use_figma": {}} if self.can_write else tools

    async def status(self):
        return {"configured": True, "authorized": True, "tools": sorted(await self.list_tools())}

    async def call_tool(self, name: str, arguments: dict, *, retry: bool = True):
        if name == "create_session":
            return {"sessionId": str(uuid.uuid4())}
        if name == "get_metadata":
            return f'<page id="{arguments["nodeId"]}"/>'
        if name == "search_design_system":
            return {"results": [{"entity": "component", "query": "button", "results": [{"name": "Primary Button", "key": "abc123"}]}]}
        if name != "use_figma":
            raise AssertionError(name)
        code = arguments["code"]
        assert len(code) <= 50_000, "use_figma script exceeds 50k chars"
        self.scripts.append(code)
        if "getLocalPaintStylesAsync" in code:
            return {"colors": [{"name": "primary", "hex": "#0B5FFF"}], "typography": [{"name": "body", "family": "Inter", "style": "Regular", "size": 14}]}
        if "getLocalVariablesAsync" in code:
            return {"colors": [], "spacing": [{"name": "md", "value": 16}]}
        if code.startswith("const NAME"):
            name_value = json.loads(code.split("\n", 1)[0][len("const NAME = "):-1])
            page_id = self.pages.setdefault(name_value, f"{len(self.pages) + 1}:0")
            return {"pageId": page_id, "reused": False, "createdNodeIds": [page_id]}
        if self.fail_frame_builds:
            self.fail_frame_builds -= 1
            raise FigmaMCPError("simulated Figma MCP failure")
        self._node += 1
        start = int(re.search(r"const START = (\d+);", code).group(1))
        nodes = json.loads(re.search(r"^const F = (.*);$", code, re.M).group(1))["nodes"]
        return {"frameId": f"{self._node}:1", "createdNodeIds": [], "warnings": [],
                "nodeIds": {str(i): f"{self._node}:{i + 2}" for i in range(start, len(nodes))}}
