import pytest

from ai_agents.schemas.design_schema import ColorToken, DesignTokens, ScreenDesign, UIElement, validate_design_spec
from integrations.figma.mcp.runtime_js import MAX_SCRIPT_CHARS, frame_script, split_frame
from integrations.figma.render_plan.compiler import compile_design
from integrations.figma.render_plan.schema import RenderFrame, RenderNode
from sdlc_platform.schemas.jira_plan import JiraEpicItem, JiraPlan, JiraTaskItem, normalize_plan
from tests.fakes import design_spec


def test_valid_spec_passes_and_compiles_per_breakpoint():
    spec = design_spec()
    assert validate_design_spec(spec) == []
    document = compile_design(spec, "FEAT-0001 · Design v1", components={"primary button": "key:abc"})
    assert [(f.screen, f.breakpoint) for f in document.frames] == [
        ("Pause SIP", "desktop"), ("Pause SIP", "mobile"), ("Pause Confirmation", "desktop"), ("Pause Confirmation", "mobile")]
    mobile = document.frames[1]
    assert "Banner" not in [n.name for n in mobile.nodes]  # hidden_on: mobile
    assert "Banner" in [n.name for n in document.frames[0].nodes]


def test_invalid_spec_is_caught_before_figma():
    spec = design_spec()
    bad = spec.model_copy(update={
        "tokens": DesignTokens(colors=[ColorToken(name="primary", hex="blue")]),
        "screens": [
            spec.screens[0].model_copy(update={"elements": [
                UIElement(id="a", parent_id="b", element_type="container", name="A"),
                UIElement(id="b", parent_id="a", element_type="container", name="B"),
            ]}),
            spec.screens[1].model_copy(update={"elements": [
                UIElement(id="x", element_type="text", name="one"),
                UIElement(id="x", element_type="text", name="dup"),
            ]}),
        ],
    })
    problems = validate_design_spec(bad)
    assert any("invalid hex" in p for p in problems)
    assert any("duplicate element ids" in p for p in problems)
    assert any("cycle" in p for p in problems)
    assert any("unknown element 'cta'" in p for p in problems)  # interaction points at a removed element


def test_v1_prose_spec_still_renders():
    spec = design_spec().model_copy(update={"tokens": None, "screens": [
        ScreenDesign(screen_name="Legacy", purpose="old style", layout="list", user_actions=["Tap pause"])]})
    document = compile_design(spec, "legacy")
    assert len(document.frames) == 3 and any(n.text == "• Tap pause" for n in document.frames[0].nodes)


def test_render_node_rejects_bad_colour_and_forward_parent():
    with pytest.raises(ValueError):
        RenderNode(kind="text", parent=-1, name="x", color="red")
    with pytest.raises(ValueError):
        RenderFrame(screen="s", breakpoint="mobile", name="s", width=390, height=844, x=0, y=0,
                    nodes=[RenderNode(kind="text", parent=1, name="a"), RenderNode(kind="container", parent=-1, name="b")])


def test_large_frames_are_split_under_use_figma_limit():
    nodes = [RenderNode(kind="container", parent=-1, name="root")] + [
        RenderNode(kind="text", parent=0, name=f"line {i}", text="x" * 400) for i in range(400)]
    frame = RenderFrame(screen="big", breakpoint="desktop", name="big", width=1440, height=1024, x=0, y=0, nodes=nodes)
    ranges = split_frame(frame)
    assert len(ranges) > 1 and ranges[0][0] == 0 and ranges[-1][1] == len(nodes)
    for start, end in ranges:
        chunk = frame.model_copy(update={"nodes": nodes[:end]})
        script = frame_script("1:0", chunk, start=start, root_id="2:0", known={i: f"9:{i}" for i in range(start)})
        assert len(script) <= MAX_SCRIPT_CHARS


def test_runtime_script_follows_figma_rules():
    document = compile_design(design_spec(), "page")
    script = frame_script("1:0", document.frames[0])
    assert "return {" in script and "(async" not in script and "figma.notify" not in script
    assert "setCurrentPageAsync" in script and script.count("setCurrentPageAsync") == 1
    assert "loadAllPagesAsync" not in script and "setPluginData" not in script


def test_jira_plan_keys_are_stable_across_revisions():
    first = normalize_plan(JiraPlan(epic=JiraEpicItem(title="E", description="d"), tasks=[
        JiraTaskItem(title="UI", description="d", team="frontend"), JiraTaskItem(title="API", description="d", team="backend")]))
    assert [t.item_key for t in first.tasks] == ["T1", "T2"]
    revised = normalize_plan(JiraPlan(epic=first.epic, tasks=[
        JiraTaskItem(title="API", description="changed", team="backend"), JiraTaskItem(title="QA", description="d", team="qa")]),
        previous=first)
    assert [(t.title, t.item_key) for t in revised.tasks] == [("API", "T2"), ("QA", "T3")]
    duplicate = normalize_plan(JiraPlan(epic=first.epic, tasks=[
        JiraTaskItem(item_key="T1", title="a", description="d", team="qa"), JiraTaskItem(item_key="T1", title="b", description="d", team="qa")]))
    assert len({t.item_key for t in duplicate.tasks}) == 2
