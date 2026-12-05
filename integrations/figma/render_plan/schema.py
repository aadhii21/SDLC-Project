"""Render document: the validated contract between Python and the Figma
runtime script (integrations/figma/mcp/runtime_js.py).

All design decisions are resolved in Python (compiler.py): token names become
concrete colours/fonts, responsive visibility is applied per breakpoint, and
each node references its parent by index. The JS runtime only builds what it
is given. Nothing reaches Figma without passing these models.
"""
import re
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")

NodeKind = Literal[
    "container", "text", "button", "input", "dropdown", "checkbox", "radio", "toggle",
    "card", "image", "icon", "divider", "badge", "spacer", "instance",
]
FontStyle = Literal["Regular", "Medium", "Semi Bold", "Bold"]


class RenderNode(BaseModel):
    kind: NodeKind
    parent: int = Field(ge=-1, description="Index of the parent node in the same list; -1 = screen frame")
    name: str = Field(max_length=200)
    text: str = Field(default="", max_length=2000)
    layout: Literal["V", "H"] = "V"
    spacing: int = Field(default=8, ge=0, le=256)
    padding: int = Field(default=0, ge=0, le=256)
    fill_width: bool = True
    fill: Optional[str] = None       # background colour
    stroke: Optional[str] = None     # border colour
    color: Optional[str] = None      # text colour
    radius: int = Field(default=0, ge=0, le=999)
    font_family: str = "Inter"
    font_style: FontStyle = "Regular"
    font_size: int = Field(default=14, ge=6, le=128)
    height: int = Field(default=0, ge=0, le=4000)   # 0 = hug content
    width: int = Field(default=0, ge=0, le=4000)    # 0 = fill/hug
    component_key: str = ""   # library component to import (instance)
    component_name: str = ""  # local component to instantiate (instance)

    @field_validator("fill", "stroke", "color")
    @classmethod
    def _hex(cls, value):
        if value is not None and not HEX.match(value):
            raise ValueError(f"invalid colour {value!r}")
        return value


class RenderFrame(BaseModel):
    screen: str
    breakpoint: Literal["desktop", "tablet", "mobile"]
    name: str
    width: int = Field(ge=100, le=10000)
    height: int = Field(ge=100, le=10000)
    x: int
    y: int
    background: str = "#FFFFFF"
    padding: int = Field(default=24, ge=0, le=256)
    spacing: int = Field(default=16, ge=0, le=256)
    nodes: List[RenderNode] = Field(default_factory=list)

    @field_validator("nodes")
    @classmethod
    def _parents_precede_children(cls, nodes):
        for index, node in enumerate(nodes):
            if node.parent >= index:
                raise ValueError(f"node {index} ({node.name}) references parent {node.parent} that does not precede it")
            if node.parent >= 0 and nodes[node.parent].kind not in ("container", "card", "button", "input", "dropdown", "badge"):
                raise ValueError(f"node {index} ({node.name}) has non-container parent {nodes[node.parent].kind}")
        return nodes


class RenderDocument(BaseModel):
    page_name: str = Field(max_length=200)
    frames: List[RenderFrame] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)

    @property
    def screen_names(self) -> List[str]:
        seen: List[str] = []
        for frame in self.frames:
            if frame.screen not in seen:
                seen.append(frame.screen)
        return seen
