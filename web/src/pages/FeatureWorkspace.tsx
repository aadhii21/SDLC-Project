import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { ArtifactDetail, DesignType, FeatureDetail, LogEntry, Stage } from "../api/types";
import ApprovalPanel from "../components/ApprovalPanel";
import CommentsPanel from "../components/CommentsPanel";
import DesignTrack from "../components/DesignTrack";
import JiraPlanEditor, { type JiraPlan } from "../components/JiraPlanEditor";
import LogsPanel from "../components/LogsPanel";
import PrdEditor, { type Prd } from "../components/PrdEditor";
import StatusBadge from "../components/StatusBadge";
import VersionHistory from "../components/VersionHistory";
import { formatDate, useResource, useSession } from "../hooks";

const BUSY = new Set(["generating", "revision_in_progress", "executing"]);
// Design stages are rendered by DesignTrack (one independent section per type).
const DESIGN_TYPE_BY_STAGE: Record<string, DesignType> = { design_web: "web", design_mobile: "mobile" };

function isBusy(detail: FeatureDetail): boolean {
  return detail.runs.some((r) => r.status === "running") || detail.stages.some((s) => BUSY.has(s.status))
    || detail.figma_references.some((r) => r.status === "rendering" || r.status === "pending");
}

export default function FeatureWorkspace() {
  const { featureId = "" } = useParams();
  const { notify } = useSession();
  const feature = useResource(() => api.get<FeatureDetail>(`/api/features/${featureId}`), [featureId], isBusy);
  const [tab, setTab] = useState<string>("overview");
  const detail = feature.data;

  useEffect(() => {  // open the stage that needs attention on first load
    if (detail && tab === "overview") {
      const waiting = detail.stages.find((s) => s.status === "awaiting_review");
      if (waiting) setTab(waiting.key);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail?.feature.id]);

  if (feature.error) return <div className="banner bad">{feature.error}</div>;
  if (!detail) return <div className="empty"><span className="spinner" /></div>;

  async function retry(stage: string) {
    try {
      await api.post(`/api/features/${featureId}/stages/${stage}/retry`);
      notify("Retrying…");
      feature.reload();
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), true);
    }
  }

  // Design lanes show their own failures inside their section.
  const failedMain = detail.runs.find((r) => r.lane === "main" && r.status === "waiting" && r.waiting_on?.kind === "retry");
  const crashed = detail.runs.filter((r) => r.status === "failed");
  return (
    <div>
      <div className="page-head">
        <div>
          <div className="muted"><Link to="/">Dashboard</Link> / {detail.feature.key}</div>
          <h1>{detail.feature.title}</h1>
          <div className="pill-list">
            <StatusBadge status={detail.feature.status} />
            <span className="muted">Created by {detail.feature.created_by} · {formatDate(detail.feature.created_at)}</span>
          </div>
        </div>
      </div>

      {failedMain?.waiting_on && (
        <div className="banner bad">
          <b>{failedMain.waiting_on.stage} step failed:</b> {failedMain.waiting_on.error}
          <div style={{ marginTop: 6 }}><button className="small" onClick={() => retry(failedMain.waiting_on!.stage)}>Retry safely</button></div>
        </div>
      )}
      {crashed.map((r) => <div key={r.id} className="banner bad">Workflow error ({r.lane}): {r.error}</div>)}

      <div className="pipeline">
        {detail.stages.map((stage, i) => (
          <button key={stage.key} className={`pipe-step ${tab === stage.key ? "active" : ""}`} onClick={() => setTab(stage.key)}>
            <div className="num">Stage {i + 1}</div>
            <div className="name">{stage.title}</div>
            <div className="chips">
              <StatusBadge status={stage.status} />
              {stage.artifact?.current_version_number ? <span className="muted">v{stage.artifact.current_version_number}</span> : null}
            </div>
          </button>
        ))}
      </div>

      <div className="tabs" role="tablist">
        {[["overview", "Overview"], ...detail.stages.map((s) => [s.key, s.title]), ["logs", "Execution log"]].map(([key, label]) => (
          <button key={key} role="tab" className={`tab ${tab === key ? "active" : ""}`} onClick={() => setTab(key)}>{label}</button>
        ))}
      </div>

      {tab === "overview" && <Overview detail={detail} />}
      {tab === "logs" && <Logs featureId={featureId} />}
      {detail.stages.map((stage) => tab === stage.key && (DESIGN_TYPE_BY_STAGE[stage.key]
        ? <DesignTrack key={stage.key} featureId={featureId} designType={DESIGN_TYPE_BY_STAGE[stage.key]} onChanged={feature.reload} />
        : <StageView key={stage.key} featureId={featureId} stage={stage} feature={detail} onChanged={feature.reload} />
      ))}
    </div>
  );
}

function Overview({ detail }: { detail: FeatureDetail }) {
  return (
    <div className="grid two">
      <div className="card">
        <h2>Request</h2>
        <p style={{ whiteSpace: "pre-wrap" }}>{detail.feature.description}</p>
        {detail.feature.business_context && <><h3>Business context</h3><p style={{ whiteSpace: "pre-wrap" }}>{detail.feature.business_context}</p></>}
        {detail.feature.reference_links.length > 0 && (
          <><h3>References</h3><ul className="list">{detail.feature.reference_links.map((l) => <li key={l}><a href={l} target="_blank" rel="noreferrer">{l}</a></li>)}</ul></>)}
        {detail.attachments.length > 0 && (
          <><h3>Attachments</h3><ul className="list">{detail.attachments.map((a) => (
            <li key={a.id}>{a.filename} <span className="muted">({Math.ceil(a.size_bytes / 1024)} KB{a.redactions ? `, ${a.redactions} values redacted` : ""}{a.has_text ? "" : ", not text-indexed"})</span></li>))}</ul></>)}
      </div>
      <div>
        <div className="card">
          <h2>Stages</h2>
          <ul className="timeline">{detail.stages.map((s) => (
            <li key={s.key}><div className="row"><b>{s.title}</b><span className="fixed"><StatusBadge status={s.status} /></span></div>
              {s.detail && <div className="muted">{s.detail}</div>}</li>))}</ul>
        </div>
        <div className="card">
          <h2>Jira</h2>
          {detail.jira_issues.length === 0 ? <p className="muted">No issues created yet (created only after the Jira plan is approved).</p> : (
            <ul className="list">{detail.jira_issues.map((i) => (
              <li key={i.id}>{i.issue_url ? <a href={i.issue_url} target="_blank" rel="noreferrer">{i.issue_key}</a> : <StatusBadge status={i.status} />} {i.summary}</li>))}</ul>)}
        </div>
        <div className="card">
          <h2>Figma</h2>
          {detail.figma_references.length === 0 ? <p className="muted">No designs yet.</p> : (
            <ul className="list">{detail.figma_references.map((r) => (
              <li key={r.id}><StatusBadge status={r.status} />{" "}
                {r.page_url ? <a href={r.page_url} target="_blank" rel="noreferrer">{r.page_name ?? `${r.screens.length} screen(s)`}</a>
                  : <span className="muted">{r.design_type} design: {r.error ?? "rendering…"}</span>}</li>))}</ul>)}
        </div>
        {detail.related_features.length > 0 && (
          <div className="card">
            <h2>Similar features used as context</h2>
            <ul className="list">{detail.related_features.map((f) => (
              <li key={f.feature_id}><Link to={`/features/${f.feature_id}`}>{f.key}</Link> {f.title} <span className="muted">({f.score})</span></li>))}</ul>
          </div>
        )}
      </div>
    </div>
  );
}

function Logs({ featureId }: { featureId: string }) {
  const logs = useResource(() => api.get<LogEntry[]>(`/api/features/${featureId}/logs`), [featureId]);
  return <div className="card">{logs.data ? <LogsPanel logs={logs.data} /> : <span className="spinner" />}</div>;
}

function StageView({ featureId, stage, feature, onChanged }: {
  featureId: string; stage: Stage; feature: FeatureDetail; onChanged: () => void;
}) {
  const { notify } = useSession();
  const versionKey = `${stage.artifact?.current_version_id}:${stage.artifact?.status}:${stage.status}`;
  const artifact = useResource(async () => {
    if (!stage.artifact) return null;
    const data = await api.get<ArtifactDetail>(`/api/features/${featureId}/artifacts/${stage.key}`);
    return data;
  }, [featureId, stage.key, versionKey]);
  const [editing, setEditing] = useState(false);
  const [jsonMode, setJsonMode] = useState(false);
  const [draft, setDraft] = useState<Record<string, any> | null>(null);
  const [jsonText, setJsonText] = useState("");
  const [conflict, setConflict] = useState(false);
  const data = artifact.data;

  if (!stage.artifact) {
    const message = BUSY.has(stage.status) ? <><span className="spinner" /> Generating {stage.title.toLowerCase()}…</>
      : stage.status === "failed" ? <>Generation failed: {stage.detail}</> : <>This stage starts after the previous stage is approved.</>;
    return <div className="card empty">{message}</div>;
  }
  if (!data?.current) return <div className="empty"><span className="spinner" /></div>;

  const current = data.current;
  const content = editing ? draft! : current.content;

  function startEdit() {
    setDraft(structuredClone(current.content));
    setJsonText(JSON.stringify(current.content, null, 2));
    setConflict(false);
    setEditing(true);
  }

  async function save() {
    let next = draft;
    if (jsonMode) {
      try { next = JSON.parse(jsonText); } catch { notify("JSON is not valid.", true); return; }
    }
    try {
      const result = await api.put<{ created: boolean }>(`/api/artifacts/${data!.artifact.id}`,
        { base_version_id: current.id, content: next, change_summary: "Manual edit" });
      setEditing(false);
      notify(result.created ? "Saved as a new version — it needs approval." : "No changes to save.");
      onChanged();
      artifact.reload();
    } catch (e) {
      if (e instanceof ApiError && e.isConflict) setConflict(true);
      notify(e instanceof ApiError ? e.message : String(e), true);
    }
  }

  const warnings: string[] = current.generation_context?.consistency_warnings ?? [];
  const downgraded: string[] = current.generation_context?.downgraded_to_assumption ?? [];
  const evaluation = current.evaluation;

  return (
    <div className="grid two">
      <div>
        <div className="card">
          <div className="page-head" style={{ marginBottom: 8 }}>
            <div>
              <h2 style={{ margin: 0 }}>{stage.title} · v{current.version_number}</h2>
              <span className="muted">{current.change_summary} · {current.source.replace("_", " ")} by {current.created_by} · {formatDate(current.created_at)}</span>
            </div>
            <StatusBadge status={data.artifact.status} />
          </div>
          {BUSY.has(stage.status) && <div className="banner info"><span className="spinner" /> {stage.title} is being regenerated…</div>}
          {conflict && <div className="banner bad">This artifact changed since you started editing. <button className="small" onClick={() => { setEditing(false); artifact.reload(); }}>Reload latest</button></div>}
          {data.artifact.approved_version_id === null && current.source === "manual_edit" && data.versions.some((v) => v.status === "superseded")
            && <div className="banner warn">Edited — this version needs (re-)approval before the workflow continues.</div>}
          {downgraded.length > 0 && !editing && (
            <div className="banner warn">{downgraded.length} claim(s) lacked a cited source and were marked as assumptions: {downgraded.join("; ")}</div>)}
          {evaluation && !evaluation.skipped && !editing && (
            <div className={`banner ${evaluation.passed ? "ok" : "warn"}`}>Automated review: {evaluation.passed ? "passed" : "concerns"} — {evaluation.recommendation}</div>)}

          {editing && (
            <div className="actions" style={{ marginBottom: 8 }}>
              <button className="small" onClick={() => { if (jsonMode) { try { setDraft(JSON.parse(jsonText)); } catch { notify("JSON is not valid.", true); return; } } else setJsonText(JSON.stringify(draft, null, 2)); setJsonMode(!jsonMode); }}>
                {jsonMode ? "Form editor" : "Edit as JSON"}</button>
            </div>
          )}
          {editing && jsonMode ? (
            <textarea style={{ minHeight: 480, fontFamily: "monospace", fontSize: 12 }} value={jsonText} onChange={(e) => setJsonText(e.target.value)} />
          ) : stage.key === "prd" ? (
            <PrdEditor prd={content as Prd} editing={editing} onChange={setDraft} />
          ) : stage.key === "jira" ? (
            <JiraPlanEditor plan={content as JiraPlan} editing={editing} onChange={setDraft} issues={feature.jira_issues} warnings={warnings} />
          ) : (
            <pre style={{ whiteSpace: "pre-wrap", fontSize: 12 }}>{JSON.stringify(content, null, 2)}</pre>
          )}
          {editing && (
            <div className="actions" style={{ marginTop: 12 }}>
              <button className="primary" onClick={save}>Save new version</button>
              <button onClick={() => setEditing(false)}>Cancel</button>
            </div>
          )}
        </div>
      </div>
      <div>
        <ApprovalPanel featureId={featureId} stage={stage} detail={data} editing={editing} onEdit={startEdit}
          onDecided={() => { onChanged(); artifact.reload(); }} />
        <CommentsPanel detail={data} canPromote={stage.can_review} />
        <VersionHistory detail={data} />
      </div>
    </div>
  );
}
