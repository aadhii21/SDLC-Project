"""Figma design service -- the only entry point the workflows use for Figma.

All access goes through the official Figma MCP server:
  * read design system  -> use_figma (read-only scripts) + search_design_system
  * render a design     -> use_figma (integrations/figma/mcp/runtime_js.py)
  * verify the result   -> get_metadata on the created page
Nothing is reported as generated unless the MCP calls returned node ids.
"""
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ai_agents.schemas.design_schema import DesignSpecification, FigmaGenerationResult
from config.settings import settings
from integrations.figma.mcp.client import FigmaMCPError, figma_client
from integrations.mcp.client import MCPClient, extract_json
from integrations.figma.mcp.runtime_js import ensure_page_script, frame_script, split_frame
from integrations.figma.render_plan.compiler import compile_design

logger = logging.getLogger(__name__)

DESIGN_SYSTEM_CACHE_SECONDS = 600
COMPONENT_QUERIES = ["button", "text input", "dropdown", "card", "navigation bar", "tabs", "modal",
                     "toast", "list item", "checkbox", "toggle", "badge", "header"]

STYLES_SCRIPT = """
const paints = await figma.getLocalPaintStylesAsync();
const texts = await figma.getLocalTextStylesAsync();
const toHex = c => '#' + [c.r, c.g, c.b].map(v => Math.round(v * 255).toString(16).padStart(2, '0')).join('').toUpperCase();
return {
  colors: paints.slice(0, 80).filter(s => s.paints[0] && s.paints[0].type === 'SOLID').map(s => ({ name: s.name, hex: toHex(s.paints[0].color) })),
  typography: texts.slice(0, 40).map(s => ({ name: s.name, family: s.fontName.family, style: s.fontName.style, size: s.fontSize }))
};
""".strip()

VARIABLES_SCRIPT = """
const vars = await figma.variables.getLocalVariablesAsync('COLOR');
const out = [];
const toHex = c => '#' + [c.r, c.g, c.b].map(v => Math.round(v * 255).toString(16).padStart(2, '0')).join('').toUpperCase();
for (const v of vars.slice(0, 80)) {
  const modeId = Object.keys(v.valuesByMode)[0];
  const val = modeId ? v.valuesByMode[modeId] : null;
  if (val && typeof val === 'object' && 'r' in val) out.push({ name: v.name, hex: toHex(val) });
}
const floats = await figma.variables.getLocalVariablesAsync('FLOAT');
return { colors: out, spacing: floats.slice(0, 40).map(v => { const m = Object.keys(v.valuesByMode)[0]; const val = m ? v.valuesByMode[m] : null; return typeof val === 'number' ? { name: v.name, value: val } : null; }).filter(Boolean) };
""".strip()


class FigmaNotConfiguredError(RuntimeError):
    pass


@dataclass
class DesignSystemContext:
    source: str = "none"  # figma | none
    file_keys: List[str] = field(default_factory=list)
    colors: List[dict] = field(default_factory=list)
    typography: List[dict] = field(default_factory=list)
    spacing: List[dict] = field(default_factory=list)
    components: Dict[str, str] = field(default_factory=dict)  # lower name -> "key:..." | "id:..."
    errors: List[str] = field(default_factory=list)

    def as_prompt(self) -> str:
        if self.source == "none":
            return "No existing design system could be read from Figma. Propose tokens (tokens.source = 'proposed')."
        lines = [f"EXISTING DESIGN SYSTEM (read from Figma files {', '.join(self.file_keys)}):"]
        if self.colors:
            lines.append("Colours: " + "; ".join(f"{c['name']}={c['hex']}" for c in self.colors[:60]))
        if self.typography:
            lines.append("Text styles: " + "; ".join(
                f"{t['name']}={t.get('family', 'Inter')} {t.get('style', 'Regular')} {t.get('size', 14)}" for t in self.typography[:30]))
        if self.spacing:
            lines.append("Spacing variables: " + "; ".join(f"{s['name']}={s['value']}" for s in self.spacing[:30]))
        if self.components:
            lines.append("Components (use exact names in reuse_component): " + ", ".join(sorted(self.components)[:80]))
        return "\n".join(lines)


def file_url(file_key: str, node_id: str = "", base_url: str = "") -> str:
    """Canonical Figma link for a file, or for a node inside it.

    The Figma MCP server returns file keys and node ids, not shareable URLs,
    so links are built from ids Figma itself returned (and that verify()
    confirms exist). If Figma returned a file URL (create_new_file), it is
    used as the base."""
    url = (base_url or f"https://www.figma.com/design/{file_key}").split("?", 1)[0]
    return f"{url}?node-id={node_id.replace(':', '-')}" if node_id else url


def page_name_for(feature_key: str, design_type: str, version_number: int) -> str:
    """One page per feature x design type x version, e.g. 'FEAT-0101 / WEB / v2'."""
    return f"{feature_key} / {design_type.upper()} / v{version_number}"


class FigmaDesignService:
    def __init__(self, client: Optional[MCPClient] = None):
        self.client = client or figma_client()
        self._ds_cache: Dict[str, tuple] = {}
        self._file_urls: Dict[str, str] = {}  # file key -> URL returned by create_new_file

    async def status(self) -> dict:
        status = await self.client.status()
        status["can_write"] = "use_figma" in status.get("tools", [])
        status["target_file_key"] = settings.figma_target_file_key or None
        status["plan_key_configured"] = bool(settings.figma_plan_key)
        status["design_system_files"] = settings.csv(settings.figma_design_system_file_keys)
        return status

    async def _use_figma(self, file_key: str, code: str, description: str, session_id: Optional[str]) -> dict:
        args = {"fileKey": file_key, "code": code, "description": description[:2000]}
        if session_id:
            args["sessionId"] = session_id
        return extract_json(await self.client.call_tool("use_figma", args))

    async def _session(self, file_key: str, description: str) -> Optional[str]:
        if not await self.client.has_tool("create_session"):
            return None
        try:
            result = await self.client.call_tool("create_session", {"fileKey": file_key, "description": description[:2000]})
            data = extract_json(result) if not isinstance(result, str) else None
            if isinstance(data, dict):
                return data.get("sessionId") or data.get("id")
            match = re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", str(result))
            return match.group(0) if match else None
        except FigmaMCPError as error:
            logger.warning("create_session failed (continuing without session): %s", error)
            return None

    async def design_system_context(self, file_keys: Optional[List[str]] = None) -> DesignSystemContext:
        keys = file_keys or settings.csv(settings.figma_design_system_file_keys)
        if not keys:
            return DesignSystemContext()
        cache_key = ",".join(keys)
        cached = self._ds_cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < DESIGN_SYSTEM_CACHE_SECONDS:
            return cached[1]
        ctx = DesignSystemContext(source="figma", file_keys=keys)
        for key in keys:
            try:
                styles = await self._use_figma(key, STYLES_SCRIPT, "Read local paint and text styles (read-only)", None)
                ctx.colors += styles.get("colors", [])
                ctx.typography += styles.get("typography", [])
                variables = await self._use_figma(key, VARIABLES_SCRIPT, "Read local colour and number variables (read-only)", None)
                ctx.colors += variables.get("colors", [])
                ctx.spacing += variables.get("spacing", [])
            except FigmaMCPError as error:
                ctx.errors.append(f"{key}: {error}")
            try:
                if await self.client.has_tool("search_design_system"):
                    result = await self.client.call_tool("search_design_system", {
                        "fileKey": key,
                        "queries": [{"entity": "component", "query": q} for q in COMPONENT_QUERIES],
                    })
                    data = extract_json(result) if result else {}
                    for group in (data or {}).get("results", []):
                        for item in group.get("results", group.get("items", [])) or []:
                            name, comp_key = item.get("name"), item.get("key") or item.get("componentKey")
                            if name and comp_key:
                                ctx.components.setdefault(name.strip().lower(), f"key:{comp_key}")
            except (FigmaMCPError, json.JSONDecodeError) as error:
                ctx.errors.append(f"{key} components: {error}")
        if not (ctx.colors or ctx.typography or ctx.components):
            ctx.source = "none"
        self._ds_cache[cache_key] = (time.monotonic(), ctx)
        return ctx

    async def _target_file(self, feature_key: str, feature_title: str, existing_file_key: Optional[str]) -> str:
        if existing_file_key:
            return existing_file_key
        if settings.figma_target_file_key:
            return settings.figma_target_file_key
        if not settings.figma_plan_key:
            raise FigmaNotConfiguredError("Set FIGMA_TARGET_FILE_KEY (existing design file) or FIGMA_PLAN_KEY (to create files).")
        result = extract_json(await self.client.call_tool("create_new_file", {
            "fileName": f"{feature_key} — {feature_title}"[:200], "planKey": settings.figma_plan_key, "editorType": "design",
        }, retry=False))
        file_key = (result or {}).get("fileKey") or (result or {}).get("file_key") or (result or {}).get("key")
        if not file_key:
            raise FigmaMCPError(f"create_new_file returned no file key: {result}")
        returned_url = (result or {}).get("fileUrl") or (result or {}).get("url")
        if isinstance(returned_url, str) and returned_url.startswith("https://"):
            self._file_urls[file_key] = returned_url
        return file_key

    async def render(
        self,
        spec: DesignSpecification,
        *,
        feature_key: str,
        feature_title: str,
        version_number: int,
        design_type: str = "web",
        components: Optional[Dict[str, str]] = None,
        screens: Optional[List[str]] = None,
        existing_file_key: Optional[str] = None,
    ) -> FigmaGenerationResult:
        if not await self.client.has_tool("use_figma"):
            raise FigmaNotConfiguredError("Connected Figma MCP server does not expose use_figma (write) -- cannot generate designs.")
        page_name = page_name_for(feature_key, design_type, version_number)
        document = compile_design(spec, page_name, components=components, screens=screens)
        if not document.frames:
            raise ValueError("design has no screens to render")

        file_key = await self._target_file(feature_key, feature_title, existing_file_key)
        session_id = await self._session(file_key, f"Generate {page_name} for feature '{feature_title}' from an approved spec")
        page = await self._use_figma(file_key, ensure_page_script(page_name), f"Create or reuse page {page_name}", session_id)
        page_id = page["pageId"]

        frames, warnings = [], list(document.warnings)
        for frame in document.frames:
            known: Dict[int, str] = {}
            root_id: Optional[str] = None
            for start, end in split_frame(frame):
                chunk = frame.model_copy(update={"nodes": frame.nodes[:end]})
                result = await self._use_figma(
                    file_key, frame_script(page_id, chunk, start=start, root_id=root_id, known=known),
                    f"Build frame '{frame.name}' nodes {start}-{end}", session_id,
                )
                root_id = result["frameId"]
                known.update({int(k): v for k, v in (result.get("nodeIds") or {}).items()})
                warnings += result.get("warnings") or []
            frames.append({"screen": frame.screen, "breakpoint": frame.breakpoint, "node_id": root_id,
                           "url": file_url(file_key, root_id, self._file_urls.get(file_key, ""))})

        base = self._file_urls.get(file_key, "")
        return FigmaGenerationResult(
            file_key=file_key,
            file_url=file_url(file_key, base_url=base),
            page_url=file_url(file_key, page_id, base),
            page_name=page_name,
            success=True,
            built_screens=document.screen_names,
            notes=f"Rendered {len(frames)} frame(s) via Figma MCP use_figma on page '{page_name}'.",
            page_node_id=page_id,
            frames=frames,
            warnings=sorted(set(warnings)),
        )

    async def verify(self, file_key: str, node_id: str) -> bool:
        """True only if Figma confirms the node exists."""
        try:
            result = await self.client.call_tool("get_metadata", {"fileKey": file_key, "nodeId": node_id}, retry=False)
            return bool(result) and node_id.replace("-", ":") in str(result).replace("-", ":")
        except FigmaMCPError as error:
            logger.warning("Figma verify failed for %s %s: %s", file_key, node_id, error)
            return False


_service: Optional[FigmaDesignService] = None


def get_figma_service() -> FigmaDesignService:
    global _service
    if _service is None:
        _service = FigmaDesignService()
    return _service


def set_figma_service(service: Optional[FigmaDesignService]) -> None:
    global _service
    _service = service
