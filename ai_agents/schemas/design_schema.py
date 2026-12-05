"""Design specification schemas.

v1 fields (screens/components/states as prose) are unchanged so the Slack
pipeline and its existing Mongo checkpoints keep loading. The v2 fields below
are optional additions that describe an executable UI -- design tokens, frame
sizes per breakpoint, a flat element hierarchy (parent_id) and interactions --
which integrations/figma/render_plan/compiler.py turns into real, editable
Figma frames. A flat list (instead of a recursive tree) keeps the JSON schema
simple enough for structured-output mode and makes hierarchy validation
(unknown parents, cycles) explicit -- see validate_design_spec().
"""
import re
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


class UIComponent (BaseModel):
    name:str
    type:str
    description:str
    states:List[str]=Field(default_factory=list)
    validation:List[str]=Field(default_factory=list)


# --- v2: design tokens -------------------------------------------------------------

class ColorToken(BaseModel):
    name: str = Field(description="Token name, e.g. primary, surface, text-primary, error")
    hex: str = Field(description="#RRGGBB")
    usage: str = ""


class TypographyToken(BaseModel):
    name: str = Field(description="e.g. heading-1, body, caption, button")
    font_family: str = "Inter"
    font_size: int = 14
    font_weight: Literal["Regular", "Medium", "Semi Bold", "Bold"] = "Regular"
    line_height: int = 0


class SpacingToken(BaseModel):
    name: str = Field(description="e.g. xs, sm, md, lg, xl")
    value: int


class DesignTokens(BaseModel):
    source: Literal["existing_design_system", "proposed"] = Field(
        default="proposed",
        description="existing_design_system only if the values came from the provided design-system context",
    )
    colors: List[ColorToken] = Field(default_factory=list)
    typography: List[TypographyToken] = Field(default_factory=list)
    spacing: List[SpacingToken] = Field(default_factory=list)
    corner_radius: int = 8


# --- v2: frames, elements, interactions -------------------------------------------

Breakpoint = Literal["desktop", "tablet", "mobile"]

ElementType = Literal[
    "container", "text", "button", "input", "dropdown", "checkbox", "radio", "toggle",
    "card", "list", "list_item", "image", "icon", "navigation", "tabs", "table",
    "divider", "badge", "modal", "toast", "spacer",
]


class FrameSpec(BaseModel):
    breakpoint: Breakpoint
    width: int = Field(description="desktop 1440, tablet 834, mobile 390 unless the design system says otherwise")
    height: int = Field(description="Minimum height; content may extend it")


class UIElement(BaseModel):
    id: str = Field(description="Unique within the screen, e.g. header, amount_input, confirm_btn")
    parent_id: Optional[str] = Field(default=None, description="id of the containing element; null for top level")
    element_type: ElementType
    name: str
    text: str = Field(default="", description="Visible label/content/placeholder")
    variant: str = Field(default="", description="primary | secondary | ghost | danger | ... for buttons; filled | outlined for inputs")
    typography: str = Field(default="", description="Typography token name for text")
    color: str = Field(default="", description="Color token name for text or fill")
    layout: Literal["vertical", "horizontal"] = "vertical"
    spacing: int = 8
    padding: int = 0
    fill_width: bool = Field(default=True, description="Stretch to parent width")
    reuse_component: str = Field(default="", description="Exact name of an existing design-system component to instantiate, if one fits")
    states: List[str] = Field(default_factory=list)
    hidden_on: List[Breakpoint] = Field(default_factory=list, description="Breakpoints where this element is not shown")


class Interaction(BaseModel):
    element_id: str
    trigger: Literal["tap", "hover", "submit", "change", "load", "swipe"] = "tap"
    action: str = Field(description="What happens, e.g. 'validate and open confirmation modal'")
    target_screen: str = ""


class AppPage(BaseModel):
    name: str
    screens: List[str] = Field(default_factory=list)


class ScreenDesign(BaseModel):
    screen_name: str
    purpose: str
    layout : str
    components:List[UIComponent]=Field(default_factory=list)
    user_actions:List[str]=Field(default_factory=list)
    navigation:List[str]=Field(default_factory=list)
    error_states:List[str]=Field(default_factory=list)
    empty_states:List[str]=Field(default_factory=list)
    loading_states:List[str]=Field(default_factory=list)
    responsive_requirements:List[str]= Field(default_factory=list)
    # v2
    page: str = ""
    acceptance_criteria_covered: List[str] = Field(default_factory=list)
    frames: List[FrameSpec] = Field(default_factory=list)
    elements: List[UIElement] = Field(default_factory=list)
    interactions: List[Interaction] = Field(default_factory=list)
    status: Literal["new", "modified", "unchanged"] = "new"


class DesignSpecification(BaseModel):
    feature_name:str
    design_summary:str
    existing_design_link:Optional[str]=None
    screens:List[ScreenDesign]=Field(default_factory=list)
    reusable_components:List[str]=Field(default_factory=list)
    accessibility_requirements:List[str]=Field(default_factory=list)
    design_system_rules:List[str]=Field(default_factory=list)
    assumptions:List[str]=Field(default_factory=list)
    design_dependencies:List[str]=Field(default_factory=list)
    figma_required:bool=True
    # v2
    pages: List[AppPage] = Field(default_factory=list)
    tokens: Optional[DesignTokens] = None
    user_journeys: List[str] = Field(default_factory=list)
    missing_requirements: List[str] = Field(default_factory=list)
    ambiguities: List[str] = Field(default_factory=list)


class FigmaGenerationResult(BaseModel):
    file_key: str
    file_url: str = Field(description="URL of the Figma file")
    page_url: str = Field(default="", description="URL that opens this version's page directly")
    page_name: str = ""
    success: bool = True
    built_screens: List[str] = Field(default_factory=list)
    notes: str = ""
    # v2 plugin reports these; v1 plugin leaves them empty.
    page_node_id: str = ""
    frames: List[dict] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


# --- Validation (runs BEFORE anything is sent to Figma) -----------------------------

MAX_ELEMENTS_PER_SCREEN = 250
MAX_FRAME_DIMENSION = 10000


def validate_design_spec(spec: DesignSpecification) -> List[str]:
    """Semantic checks Pydantic can't express. Returns a list of problems;
    empty means the spec is safe to compile and execute in Figma."""
    problems: List[str] = []
    if not spec.screens:
        problems.append("design has no screens")

    token_colors = {}
    if spec.tokens:
        for color in spec.tokens.colors:
            if not HEX_COLOR.match(color.hex):
                problems.append(f"color token '{color.name}' has invalid hex '{color.hex}' (expected #RRGGBB)")
            token_colors[color.name] = color.hex
        for typo in spec.tokens.typography:
            if not 6 <= typo.font_size <= 128:
                problems.append(f"typography token '{typo.name}' font_size {typo.font_size} out of range 6-128")
        for space in spec.tokens.spacing:
            if not 0 <= space.value <= 256:
                problems.append(f"spacing token '{space.name}' value {space.value} out of range 0-256")
    typography_names = {t.name for t in (spec.tokens.typography if spec.tokens else [])}

    names = [s.screen_name.strip().lower() for s in spec.screens]
    duplicates = {n for n in names if names.count(n) > 1}
    for dup in duplicates:
        problems.append(f"duplicate screen name '{dup}'")

    screen_names = {s.screen_name for s in spec.screens}
    for screen in spec.screens:
        label = f"screen '{screen.screen_name}'"
        if not screen.screen_name.strip():
            problems.append("a screen has an empty name")
        for frame in screen.frames:
            if not (100 <= frame.width <= MAX_FRAME_DIMENSION and 100 <= frame.height <= MAX_FRAME_DIMENSION):
                problems.append(f"{label}: {frame.breakpoint} frame {frame.width}x{frame.height} out of range")
        breakpoints = [f.breakpoint for f in screen.frames]
        if len(set(breakpoints)) != len(breakpoints):
            problems.append(f"{label}: duplicate breakpoint frames")
        if len(screen.elements) > MAX_ELEMENTS_PER_SCREEN:
            problems.append(f"{label}: {len(screen.elements)} elements exceeds limit {MAX_ELEMENTS_PER_SCREEN}")

        ids = [e.id for e in screen.elements]
        id_set = set(ids)
        if len(id_set) != len(ids):
            problems.append(f"{label}: duplicate element ids {sorted({i for i in ids if ids.count(i) > 1})}")
        parents = {e.id: e.parent_id for e in screen.elements}
        for element in screen.elements:
            if element.parent_id and element.parent_id not in id_set:
                problems.append(f"{label}: element '{element.id}' has unknown parent '{element.parent_id}'")
            if element.parent_id == element.id:
                problems.append(f"{label}: element '{element.id}' is its own parent")
            if element.typography and typography_names and element.typography not in typography_names:
                problems.append(f"{label}: element '{element.id}' uses unknown typography token '{element.typography}'")
            if element.color and token_colors and element.color not in token_colors and not HEX_COLOR.match(element.color):
                problems.append(f"{label}: element '{element.id}' uses unknown color '{element.color}'")
        # cycle detection
        for start in parents:
            seen, node = set(), start
            while node:
                if node in seen:
                    problems.append(f"{label}: parent cycle involving '{start}'")
                    break
                seen.add(node)
                node = parents.get(node)
        for interaction in screen.interactions:
            if interaction.element_id not in id_set and screen.elements:
                problems.append(f"{label}: interaction references unknown element '{interaction.element_id}'")
            if interaction.target_screen and interaction.target_screen not in screen_names:
                problems.append(f"{label}: interaction targets unknown screen '{interaction.target_screen}'")
    return sorted(set(problems))
