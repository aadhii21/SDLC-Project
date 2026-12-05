import type { FigmaFrame } from "../api/types";
import StatusBadge from "./StatusBadge";

/** What the review needs to know about one version's Figma page. */
export interface FigmaView {
  status: string;            // generated | generating | failed | not_configured | not_rendered
  pageUrl: string | null;    // opens this version's page directly
  pageName: string | null;
  verified: boolean;
  error: string | null;
  warnings: string[];
  frames: FigmaFrame[];
}

interface Screen {
  screen_name: string; page: string; purpose: string; status: string; elements: unknown[];
  frames: { breakpoint: string; width: number; height: number }[];
  error_states: string[]; empty_states: string[]; loading_states: string[]; acceptance_criteria_covered: string[];
}
export interface DesignSpec {
  feature_name: string; design_summary: string; screens: Screen[];
  tokens: { source: string; colors: { name: string; hex: string }[]; typography: { name: string; font_size: number; font_weight: string }[] } | null;
  ambiguities: string[]; missing_requirements: string[]; accessibility_requirements: string[];
}

/** Read-only design review: Figma links per frame, screen selection for
 *  targeted regeneration (latest version only), and the parts of the spec
 *  reviewers need. */
export default function DesignReview({ spec, figma, selected, onToggle, canRender, onRender, rendering, selectable }: {
  spec: DesignSpec; figma: FigmaView | undefined; selected: string[]; onToggle: (screen: string) => void;
  canRender: boolean; onRender: () => void; rendering: boolean; selectable: boolean;
}) {
  return (
    <div>
      <div className="section">
        <div className="row">
          <h3 style={{ margin: 0 }}>Figma</h3>
          <span className="fixed"><StatusBadge status={figma?.status ?? "pending"} /></span>
        </div>
        {figma?.status === "generated" && figma.pageUrl && (
          <p style={{ marginTop: 8 }}>
            <a href={figma.pageUrl} target="_blank" rel="noreferrer">Open “{figma.pageName}” in Figma ↗</a>
            {figma.verified ? <span className="badge ok" style={{ marginLeft: 8 }}>verified in file</span>
              : <span className="badge warn" style={{ marginLeft: 8 }}>not verified</span>}
          </p>
        )}
        {(figma?.status === "failed" || figma?.status === "not_configured") && (
          <div className="banner warn" style={{ marginTop: 8 }}>
            {figma.status === "failed" ? "Figma render failed: " : "Figma not available: "}{figma.error}
            {canRender && <div style={{ marginTop: 6 }}><button className="small" onClick={onRender} disabled={rendering}>
              {rendering ? "Rendering…" : "Retry Figma render"}</button></div>}
          </div>
        )}
        {figma?.warnings?.length ? <p className="muted">Render notes: {figma.warnings.join("; ")}</p> : null}
      </div>

      <div className="section">
        <h2 style={{ fontSize: 17 }}>{spec.feature_name}</h2>
        <p className="subtle">{spec.design_summary}</p>
        {spec.tokens && (
          <p className="muted">Design tokens: {spec.tokens.source === "existing_design_system" ? "from existing design system"
            : "PROPOSED (not from an existing design system — approve deliberately)"}</p>)}
      </div>

      <div className="section">
        <h3>Screens {selectable && <span className="muted">— select screens to revise only those</span>}</h3>
        {spec.screens.map((screen) => {
          const frames = figma?.status === "generated" ? figma.frames.filter((f) => f.screen === screen.screen_name) : [];
          return (
            <div className="task-card" key={screen.screen_name}>
              <div className="row">
                <label className="fixed" style={{ margin: 0, display: "flex", gap: 8, alignItems: "center" }}>
                  {selectable && <input type="checkbox" style={{ width: "auto" }} checked={selected.includes(screen.screen_name)}
                    onChange={() => onToggle(screen.screen_name)} />}
                  <b>{screen.screen_name}</b>
                </label>
                <span className="fixed pill-list">
                  <span className="badge">{screen.page || "—"}</span>
                  <span className={`badge ${screen.status === "modified" ? "warn" : screen.status === "new" ? "info" : ""}`}>{screen.status}</span>
                  <span className="badge">{screen.elements.length} elements</span>
                </span>
              </div>
              <p className="subtle" style={{ marginTop: 6 }}>{screen.purpose}</p>
              <div className="pill-list">
                {frames.length ? frames.map((f) => <a key={f.node_id} className="badge accent" href={f.url} target="_blank" rel="noreferrer">{f.breakpoint} ↗</a>)
                  : screen.frames.map((f) => <span key={f.breakpoint} className="badge">{f.breakpoint} {f.width}×{f.height}</span>)}
              </div>
              {(screen.error_states.length > 0 || screen.empty_states.length > 0) && (
                <p className="muted" style={{ marginTop: 6 }}>
                  States: {[...screen.loading_states.map((s) => `loading: ${s}`), ...screen.empty_states.map((s) => `empty: ${s}`),
                    ...screen.error_states.map((s) => `error: ${s}`)].join(" · ")}
                </p>)}
            </div>
          );
        })}
      </div>

      {spec.ambiguities.length + spec.missing_requirements.length > 0 && (
        <div className="section">
          <h3>Needs product input</h3>
          <ul className="list">
            {spec.missing_requirements.map((m) => <li key={m}>Missing: {m}</li>)}
            {spec.ambiguities.map((a) => <li key={a}>Ambiguous: {a}</li>)}
          </ul>
        </div>
      )}
      {spec.accessibility_requirements.length > 0 && (
        <div className="section"><h3>Accessibility</h3><ul className="list">{spec.accessibility_requirements.map((a) => <li key={a}>{a}</li>)}</ul></div>)}
    </div>
  );
}
