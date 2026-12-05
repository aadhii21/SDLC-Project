"""DesignSpecification -> RenderDocument. Every visual decision lives here
(token resolution, element anatomy, responsive visibility, canvas placement);
the Figma runtime script only executes the result.

v2 specs (screens with `elements`) render as real UI. v1 specs (prose only,
e.g. from the legacy Slack flow) are converted into an annotated layout so
one renderer serves both.
"""
from typing import Dict, List, Optional

from ai_agents.schemas.design_schema import DesignSpecification, ScreenDesign, UIElement
from integrations.figma.render_plan.schema import RenderDocument, RenderFrame, RenderNode

DEFAULT_COLORS = {
    "primary": "#1A56DB",
    "on-primary": "#FFFFFF",
    "background": "#F5F7FA",
    "surface": "#FFFFFF",
    "text-primary": "#111827",
    "text-secondary": "#4B5563",
    "muted": "#E5E7EB",
    "border": "#D1D5DB",
    "error": "#C81E1E",
    "success": "#057A55",
    "warning": "#B45309",
}
DEFAULT_TYPOGRAPHY = {
    "heading-1": ("Inter", 28, "Bold"),
    "heading-2": ("Inter", 22, "Semi Bold"),
    "heading-3": ("Inter", 18, "Semi Bold"),
    "body": ("Inter", 14, "Regular"),
    "label": ("Inter", 13, "Medium"),
    "caption": ("Inter", 12, "Regular"),
    "button": ("Inter", 14, "Semi Bold"),
}
DEFAULT_FRAMES = {"desktop": (1440, 1024), "tablet": (834, 1194), "mobile": (390, 844)}
BREAKPOINT_ORDER = ["desktop", "tablet", "mobile"]
CANVAS_GAP = 160


class _Tokens:
    def __init__(self, spec: DesignSpecification):
        self.colors: Dict[str, str] = dict(DEFAULT_COLORS)
        self.type: Dict[str, tuple] = dict(DEFAULT_TYPOGRAPHY)
        self.radius = 8
        if spec.tokens:
            self.colors.update({c.name: c.hex.upper() for c in spec.tokens.colors})
            self.type.update({t.name: (t.font_family, t.font_size, t.font_weight) for t in spec.tokens.typography})
            self.radius = spec.tokens.corner_radius

    def color(self, name: str, fallback: str) -> str:
        if name.startswith("#") and len(name) == 7:
            return name.upper()
        return self.colors.get(name) or self.colors.get(fallback) or DEFAULT_COLORS[fallback]

    def font(self, name: str, fallback: str = "body") -> tuple:
        return self.type.get(name) or self.type.get(fallback) or DEFAULT_TYPOGRAPHY["body"]


class _Builder:
    """Accumulates RenderNodes for one frame; returns each node's index."""

    def __init__(self, tokens: _Tokens, components: Dict[str, str], warnings: List[str]):
        self.t = tokens
        self.components = components  # lower-case name -> component key ("" = local)
        self.warnings = warnings
        self.nodes: List[RenderNode] = []

    def add(self, **kwargs) -> int:
        self.nodes.append(RenderNode(**kwargs))
        return len(self.nodes) - 1

    def text(self, parent: int, name: str, text: str, typography: str = "body", color: str = "text-primary",
             fill_width: bool = True) -> int:
        family, size, style = self.t.font(typography)
        return self.add(kind="text", parent=parent, name=name, text=text or name, color=self.t.color(color, "text-primary"),
                        font_family=family, font_size=size, font_style=style, fill_width=fill_width)

    def element(self, el: UIElement, parent: int) -> int:
        """Build one element; returns the index children should attach to."""
        t, r = self.t, self.t.radius
        if el.reuse_component:
            key = self.components.get(el.reuse_component.strip().lower())
            if key is not None:
                return self.add(kind="instance", parent=parent, name=el.name, component_key=key,
                                component_name=el.reuse_component, fill_width=el.fill_width)
            self.warnings.append(f"component '{el.reuse_component}' not found in design system; built '{el.name}' instead")

        kind = el.element_type
        if kind == "text":
            return self.text(parent, el.name, el.text, el.typography or "body", el.color or "text-primary", el.fill_width)
        if kind == "button":
            variant = (el.variant or "primary").lower()
            fill = {"primary": t.color("primary", "primary"), "danger": t.color("error", "error"),
                    "secondary": t.color("surface", "surface")}.get(variant)
            label_color = "on-primary" if variant in ("primary", "danger") else "primary"
            idx = self.add(kind="button", parent=parent, name=el.name, layout="H", spacing=8, padding=12,
                           fill=fill, stroke=t.color("primary", "primary") if variant == "secondary" else None,
                           radius=r, fill_width=el.fill_width, height=44)
            self.text(idx, f"{el.name} label", el.text or el.name, "button", label_color, fill_width=False)
            return idx
        if kind in ("input", "dropdown"):
            group = self.add(kind="container", parent=parent, name=el.name, spacing=6, fill_width=el.fill_width)
            if el.text:
                self.text(group, f"{el.name} label", el.text, "label", "text-primary")
            field = self.add(kind=kind, parent=group, name=f"{el.name} field", layout="H", padding=12, spacing=8,
                             fill=t.color("surface", "surface"), stroke=t.color("border", "border"), radius=r, height=44)
            placeholder = next((s.split(":", 1)[-1].strip() for s in el.states if s.lower().startswith("placeholder")), "")
            self.text(field, f"{el.name} value", (placeholder or "Select…") if kind == "dropdown" else (placeholder or " "),
                      "body", "text-secondary")
            return group
        if kind in ("checkbox", "radio", "toggle"):
            row = self.add(kind="container", parent=parent, name=el.name, layout="H", spacing=8, fill_width=el.fill_width)
            size = {"checkbox": (20, 20, 4), "radio": (20, 20, 10), "toggle": (36, 20, 10)}[kind]
            self.add(kind=kind, parent=row, name=f"{el.name} control", width=size[0], height=size[1], radius=size[2],
                     fill=t.color("surface", "surface"), stroke=t.color("border", "border"), fill_width=False)
            self.text(row, f"{el.name} label", el.text or el.name, "body", "text-primary", fill_width=False)
            return row
        if kind == "image":
            return self.add(kind="image", parent=parent, name=el.name, height=160, fill=t.color("muted", "muted"), radius=r)
        if kind == "icon":
            return self.add(kind="icon", parent=parent, name=el.name, width=24, height=24, fill=t.color("muted", "muted"),
                            radius=4, fill_width=False)
        if kind == "divider":
            return self.add(kind="divider", parent=parent, name=el.name, height=1, fill=t.color("border", "border"))
        if kind == "spacer":
            return self.add(kind="spacer", parent=parent, name=el.name, height=max(el.spacing, 8))
        if kind == "badge":
            idx = self.add(kind="badge", parent=parent, name=el.name, layout="H", padding=4, radius=999,
                           fill=t.color(el.color or "muted", "muted"), fill_width=False)
            self.text(idx, f"{el.name} text", el.text or el.name, "caption", "text-primary", fill_width=False)
            return idx

        # Structural kinds: container, card, list, list_item, navigation, tabs, table, modal, toast
        style = {
            "card": dict(fill=t.color("surface", "surface"), stroke=t.color("border", "border"), radius=r,
                         padding=max(el.padding, 16)),
            "modal": dict(fill=t.color("surface", "surface"), radius=r * 2, padding=max(el.padding, 24)),
            "toast": dict(fill=t.color("text-primary", "text-primary"), radius=r, padding=max(el.padding, 12)),
            "navigation": dict(fill=t.color("surface", "surface"), stroke=t.color("border", "border"),
                               padding=max(el.padding, 12)),
            "list_item": dict(stroke=t.color("border", "border"), padding=max(el.padding, 12)),
        }.get(kind, dict(padding=el.padding))
        layout = "H" if (el.layout == "horizontal" or kind in ("navigation", "tabs")) else "V"
        idx = self.add(kind="card" if kind in ("card", "modal", "toast") else "container", parent=parent,
                       name=el.name, layout=layout, spacing=el.spacing, fill_width=el.fill_width, **style)
        if el.text:
            self.text(idx, f"{el.name} title", el.text, "heading-3" if kind in ("card", "modal") else "body",
                      "on-primary" if kind == "toast" else "text-primary")
        return idx


def _screen_frames(screen: ScreenDesign, spec: DesignSpecification) -> List[tuple]:
    if screen.frames:
        frames = [(f.breakpoint, f.width, f.height) for f in screen.frames]
    else:
        frames = [(bp, *DEFAULT_FRAMES[bp]) for bp in BREAKPOINT_ORDER]
    return sorted(frames, key=lambda f: BREAKPOINT_ORDER.index(f[0]))


def _v1_elements(screen: ScreenDesign) -> List[UIElement]:
    """Prose-only (v1) screen -> annotated layout elements."""
    els = [
        UIElement(id="title", element_type="text", name="Title", text=screen.screen_name, typography="heading-1"),
        UIElement(id="purpose", element_type="text", name="Purpose", text=screen.purpose, typography="body", color="text-secondary"),
    ]

    def section(key: str, title: str, lines: List[str]):
        if not lines:
            return
        els.append(UIElement(id=key, element_type="card", name=title, text=title))
        for i, line in enumerate(lines):
            els.append(UIElement(id=f"{key}_{i}", parent_id=key, element_type="text", name=f"{title} {i + 1}", text=f"• {line}"))

    section("components", "Components", [f"{c.name} [{c.type}] — {c.description}" for c in screen.components])
    section("states", "States", [f"Loading: {s}" for s in screen.loading_states] + [f"Empty: {s}" for s in screen.empty_states]
            + [f"Error: {s}" for s in screen.error_states])
    section("actions", "User actions", screen.user_actions)
    section("navigation", "Navigation", screen.navigation)
    return els


def compile_design(
    spec: DesignSpecification,
    page_name: str,
    components: Optional[Dict[str, str]] = None,
    screens: Optional[List[str]] = None,
) -> RenderDocument:
    """`components`: design-system component name (lower-case) -> library key
    ("" for components local to the target file). `screens`: restrict
    rendering to these screen names (targeted regeneration)."""
    tokens = _Tokens(spec)
    warnings: List[str] = []
    frames: List[RenderFrame] = []
    y = 0
    selected = [s for s in spec.screens if not screens or s.screen_name in screens]
    for screen in selected:
        elements = screen.elements or _v1_elements(screen)
        row_height = 0
        x = 0
        for breakpoint, width, height in _screen_frames(screen, spec):
            builder = _Builder(tokens, components or {}, warnings)
            index_of: Dict[str, int] = {}
            hidden: set = set()
            pending = list(elements)
            # Parents before children; elements whose parent is hidden are hidden too.
            for _ in range(len(elements) + 1):
                progressed = False
                for el in list(pending):
                    if el.parent_id and el.parent_id not in index_of and el.parent_id not in hidden:
                        continue
                    pending.remove(el)
                    progressed = True
                    if breakpoint in el.hidden_on or (el.parent_id in hidden):
                        hidden.add(el.id)
                        continue
                    parent = index_of[el.parent_id] if el.parent_id else -1
                    index_of[el.id] = builder.element(el, parent)
                if not pending or not progressed:
                    break
            for el in pending:
                warnings.append(f"{screen.screen_name}: element '{el.id}' skipped (unresolvable parent '{el.parent_id}')")
            frames.append(RenderFrame(
                screen=screen.screen_name, breakpoint=breakpoint, name=f"{screen.screen_name} — {breakpoint}",
                width=width, height=height, x=x, y=y, background=tokens.color("background", "background"),
                padding=24 if breakpoint != "mobile" else 16, nodes=builder.nodes,
            ))
            x += width + CANVAS_GAP
            row_height = max(row_height, height)
        y += row_height + CANVAS_GAP * 2
    return RenderDocument(page_name=page_name, frames=frames, warnings=sorted(set(warnings)))
