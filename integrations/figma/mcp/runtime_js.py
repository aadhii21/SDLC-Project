"""Plugin-API scripts executed through the Figma MCP `use_figma` tool.

Rules followed (from Figma's figma-use guidance): top-level await/return, no
IIFE, no figma.notify / setPluginData / loadAllPagesAsync, colours in 0-1,
fonts loaded before any text mutation, FILL sizing only after appendChild,
resize() before layoutSizing*, at most one page switch per call, and every
created node id returned. Scripts are idempotent: re-running a page/frame
script replaces the frame it previously built instead of duplicating it.
"""
import json
from typing import Dict, List, Optional

from integrations.figma.render_plan.schema import RenderFrame

MAX_SCRIPT_CHARS = 48_000  # use_figma accepts 50k; keep headroom

_NODE_DEFAULTS = {
    "parent": -1, "text": "", "layout": "V", "spacing": 8, "padding": 0, "fill_width": True,
    "radius": 0, "font_family": "Inter", "font_style": "Regular", "font_size": 14,
    "height": 0, "width": 0, "component_key": "", "component_name": "",
}


def _js(value) -> str:
    # json.dumps output is a valid JS literal; escape </ and U+2028/9 defensively.
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def ensure_page_script(page_name: str) -> str:
    return f"""
const NAME = {_js(page_name)};
let page = figma.root.children.find(p => p.name === NAME);
if (page) {{
  return {{ pageId: page.id, reused: true, createdNodeIds: [] }};
}}
page = figma.createPage();
page.name = NAME;
return {{ pageId: page.id, reused: false, createdNodeIds: [page.id] }};
""".strip()


_RUNTIME = r"""
const page = await figma.getNodeByIdAsync(PAGE_ID);
if (!page || page.type !== 'PAGE') throw new Error('pageNotFound: ' + PAGE_ID);
await figma.setCurrentPageAsync(page);

const DEF = __DEFAULTS__;
const warnings = [];
const created = [];
const ids = {};
const hex = h => ({ r: parseInt(h.slice(1, 3), 16) / 255, g: parseInt(h.slice(3, 5), 16) / 255, b: parseInt(h.slice(5, 7), 16) / 255 });
const solid = h => [{ type: 'SOLID', color: hex(h) }];

const fontCache = {};
async function font(family, style) {
  const key = family + '|' + style;
  if (fontCache[key]) return fontCache[key];
  for (const f of [{ family, style }, { family: 'Inter', style }, { family: 'Inter', style: 'Regular' }]) {
    try { await figma.loadFontAsync(f); fontCache[key] = f; if (f.family !== family || f.style !== style) warnings.push('font ' + key + ' unavailable, used ' + f.family + ' ' + f.style); return f; } catch (e) { }
  }
  throw new Error('no usable font for ' + key);
}
await font('Inter', 'Regular');

function autoLayout(dir, name) {
  let f;
  if (typeof figma.createAutoLayout === 'function') { f = figma.createAutoLayout(dir, { name }); }
  else { f = figma.createFrame(); f.name = name; f.layoutMode = dir; f.primaryAxisSizingMode = 'AUTO'; f.counterAxisSizingMode = 'AUTO'; }
  f.fills = [];
  return f;
}
const isAutoLayout = n => n && 'layoutMode' in n && n.layoutMode !== 'NONE';

let root;
if (START === 0) {
  for (const existing of [...page.children]) { if (existing.name === F.name) existing.remove(); }
  root = autoLayout('VERTICAL', F.name);
  page.appendChild(root);
  root.x = F.x; root.y = F.y;
  root.resize(F.width, F.height);
  root.itemSpacing = F.spacing;
  root.paddingTop = root.paddingBottom = root.paddingLeft = root.paddingRight = F.padding;
  root.fills = solid(F.background);
  root.clipsContent = true;
  created.push(root.id);
} else {
  root = await figma.getNodeByIdAsync(ROOT_ID);
  if (!root || root.type !== 'FRAME') throw new Error('rootNotFound: ' + ROOT_ID);
}

async function parentOf(i) {
  if (i < 0) return root;
  if (ids[i]) return ids[i].node;
  const node = KNOWN[i] ? await figma.getNodeByIdAsync(KNOWN[i]) : null;
  if (!node) throw new Error('parent node ' + i + ' not found');
  ids[i] = { node };
  return node;
}

for (let i = START; i < F.nodes.length; i++) {
  const n = Object.assign({}, DEF, F.nodes[i]);
  const parent = await parentOf(n.parent);
  let node;
  if (n.kind === 'text') {
    const f = await font(n.font_family, n.font_style);
    node = figma.createText();
    node.fontName = f;
    node.fontSize = n.font_size;
    node.characters = n.text || ' ';
    if (n.color) node.fills = solid(n.color);
    parent.appendChild(node);
    if (n.fill_width && isAutoLayout(parent)) { node.textAutoResize = 'HEIGHT'; node.layoutSizingHorizontal = 'FILL'; }
    else { node.textAutoResize = 'WIDTH_AND_HEIGHT'; }
  } else if (n.kind === 'instance') {
    try {
      let comp = null;
      if (n.component_key.startsWith('key:')) comp = await figma.importComponentByKeyAsync(n.component_key.slice(4));
      else if (n.component_key.startsWith('id:')) comp = await figma.getNodeByIdAsync(n.component_key.slice(3));
      if (comp && comp.type === 'COMPONENT_SET') comp = comp.defaultVariant;
      if (!comp || comp.type !== 'COMPONENT') throw new Error('component not resolvable');
      node = comp.createInstance();
      parent.appendChild(node);
      if (n.fill_width && isAutoLayout(parent)) node.layoutSizingHorizontal = 'FILL';
    } catch (e) {
      warnings.push('instance ' + n.component_name + ' failed (' + e.message + '); placeholder created');
      node = autoLayout('VERTICAL', n.name);
      parent.appendChild(node);
    }
  } else if (['container', 'card', 'button', 'input', 'dropdown', 'badge'].includes(n.kind)) {
    node = autoLayout(n.layout === 'H' ? 'HORIZONTAL' : 'VERTICAL', n.name);
    node.itemSpacing = n.spacing;
    node.paddingTop = node.paddingBottom = node.paddingLeft = node.paddingRight = n.padding;
    if (n.kind === 'button' || n.kind === 'input' || n.kind === 'dropdown') { node.counterAxisAlignItems = 'CENTER'; }
    if (n.kind === 'button') { node.primaryAxisAlignItems = 'CENTER'; node.paddingLeft = node.paddingRight = Math.max(n.padding, 20); }
    if (n.fill) node.fills = solid(n.fill);
    if (n.stroke) { node.strokes = solid(n.stroke); node.strokeWeight = 1; }
    if (n.radius) node.cornerRadius = n.radius;
    parent.appendChild(node);
    if (n.width || n.height) { node.resize(n.width || node.width, n.height || node.height); }
    if (n.height) node.layoutSizingVertical = 'FIXED';
    if (n.fill_width && isAutoLayout(parent)) node.layoutSizingHorizontal = 'FILL';
    else if (n.width) node.layoutSizingHorizontal = 'FIXED';
  } else {
    node = figma.createRectangle();
    node.name = n.name;
    node.resize(n.width || 100, n.height || 1);
    node.fills = n.fill ? solid(n.fill) : [];
    if (n.stroke) { node.strokes = solid(n.stroke); node.strokeWeight = 1; }
    if (n.radius) node.cornerRadius = n.radius;
    parent.appendChild(node);
    if (n.fill_width && isAutoLayout(parent)) node.layoutSizingHorizontal = 'FILL';
  }
  node.name = n.name;
  ids[i] = { node };
  created.push(node.id);
}

const nodeIds = {};
for (const k of Object.keys(ids)) nodeIds[k] = ids[k].node.id;
return { frameId: root.id, screen: F.screen, breakpoint: F.breakpoint, createdNodeIds: created, nodeIds, warnings };
""".strip()


def _frame_payload(frame: RenderFrame, start: int) -> dict:
    """Nodes before `start` were built by an earlier call -- sent as 0 so
    indices stay stable without resending their content."""
    data = frame.model_dump(exclude={"nodes"})
    data["nodes"] = [
        0 if index < start else
        {k: v for k, v in node.model_dump().items() if _NODE_DEFAULTS.get(k, object()) != v and v is not None}
        for index, node in enumerate(frame.nodes)
    ]
    return data


def frame_script(page_id: str, frame: RenderFrame, *, start: int = 0, root_id: Optional[str] = None,
                 known: Optional[Dict[int, str]] = None) -> str:
    return (
        f"const PAGE_ID = {_js(page_id)};\n"
        f"const F = {_js(_frame_payload(frame, start))};\n"
        f"const START = {start};\n"
        f"const ROOT_ID = {_js(root_id or '')};\n"
        f"const KNOWN = {_js({str(k): v for k, v in (known or {}).items()})};\n"
        + _RUNTIME.replace("__DEFAULTS__", _js(_NODE_DEFAULTS))
    )


def split_frame(frame: RenderFrame) -> List[tuple]:
    """Return [(start, end)] node ranges so every script stays under the
    size limit. Each chunk script carries the whole frame payload only up to
    `end` nodes; parents of later chunks are resolved by id (KNOWN)."""
    ranges, start = [], 0
    total = len(frame.nodes)
    while True:
        end = total
        while end > start:
            trial = frame.model_copy(update={"nodes": frame.nodes[:end]})
            if len(frame_script("0:0", trial, start=start, root_id="0:0", known={i: "0:0" for i in range(start)})) <= MAX_SCRIPT_CHARS:
                break
            end = start + max(1, (end - start) // 2)
        if end == start:
            raise ValueError(f"frame '{frame.name}' node {start} alone exceeds the use_figma script size limit")
        ranges.append((start, end))
        if end >= total:
            return ranges
        start = end
