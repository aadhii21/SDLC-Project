import { useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type { DesignTrackState, DesignType, DesignVersion, DesignVersionDetail } from "../api/types";
import { formatDate, useResource, useSession } from "../hooks";
import DesignReview, { type DesignSpec, type FigmaView } from "./DesignReview";
import StatusBadge from "./StatusBadge";

const BUSY_STAGE = new Set(["generating", "revision_in_progress"]);
const LABEL: Record<DesignType, string> = { web: "Web", mobile: "Mobile" };

function isBusy(track: DesignTrackState): boolean {
  return track.run?.status === "running" || BUSY_STAGE.has(track.status)
    || track.versions.some((v) => v.generation_status === "generating");
}

function figmaView(version: DesignVersionDetail): FigmaView {
  return {
    status: version.generation_status, pageUrl: version.figma_page_url, pageName: version.figma_page_name,
    verified: version.figma_verified, error: version.generation_error, warnings: version.figma_warnings,
    frames: version.frames,
  };
}

/** One design type's complete, self-contained section: generate, review,
 *  feedback + revise, approve / reject and version history. Everything is
 *  scoped to `designType`; the other type's section has its own state. */
export default function DesignTrack({ featureId, designType, onChanged }: {
  featureId: string; designType: DesignType; onChanged: () => void;
}) {
  const { notify } = useSession();
  const base = `/api/features/${featureId}/designs/${designType}`;
  const label = LABEL[designType];
  const track = useResource(() => api.get<DesignTrackState>(base), [base], isBusy);
  const [viewingId, setViewingId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState("");
  const [rejectReason, setRejectReason] = useState("");
  const [selectedScreens, setSelectedScreens] = useState<string[]>([]);
  const [allowSpecOnly, setAllowSpecOnly] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const data = track.data;
  const shownId = viewingId ?? data?.latest_version_id ?? null;
  const shownKey = `${shownId}:${data?.versions.find((v) => v.id === shownId)?.generation_status}`;
  const shown = useResource(async () => shownId ? api.get<DesignVersionDetail>(`${base}/versions/${shownId}`) : null,
    [base, shownKey]);

  useEffect(() => { setSelectedScreens([]); }, [data?.latest_version_id]);

  if (track.error) return <div className="banner bad">{track.error}</div>;
  if (!data) return <div className="empty"><span className="spinner" /></div>;

  const latest = data.versions.find((v) => v.is_latest) ?? null;
  const pending = latest && data.pending_approval_id && latest.approval_status === "pending_review" ? latest : null;
  const working = isBusy(data);
  const failedStep = data.run?.waiting_on?.kind === "retry" ? data.run.waiting_on : null;
  const viewingLatest = shown.data?.id === data.latest_version_id;

  async function act(name: string, request: () => Promise<unknown>, done: string) {
    setBusy(name);
    try {
      await request();
      notify(done);
      track.reload();
      onChanged();
      return true;
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), true);
      if (e instanceof ApiError && e.isConflict) track.reload();
      return false;
    } finally {
      setBusy(null);
    }
  }

  const generate = () => act("generate", () => api.post(`${base}/generate`), `${label} design generation started.`)
    .then((ok) => ok && setViewingId(null));
  const revise = () => {
    if (!feedback.trim()) { notify(`Describe what should change in the ${label.toLowerCase()} design.`, true); return; }
    act("revise", () => api.post(`${base}/revise`, { feedback, target_screens: selectedScreens }),
      `${label} revision started — it will be a new version.`)
      .then((ok) => { if (ok) { setFeedback(""); setViewingId(null); } });
  };
  const approve = (version: DesignVersion) => act("approve",
    () => api.post(`${base}/versions/${version.id}/approve`, { allow_spec_only: allowSpecOnly }),
    `${label} v${version.version_number} approved.`);
  const reject = (version: DesignVersion) => {
    if (!rejectReason.trim()) { notify("Say why this version is rejected.", true); return; }
    act("reject", () => api.post(`${base}/versions/${version.id}/reject`, { feedback: rejectReason }),
      `${label} v${version.version_number} rejected.`).then((ok) => ok && setRejectReason(""));
  };
  const retryStep = () => act("retry", () => api.post(`/api/features/${featureId}/stages/${data.stage}/retry`), "Retrying…");
  const rerender = () => act("render", () => api.post(`${base}/render`), "Figma render retried.");

  return (
    <div>
      {data.latest_approved && <LatestApproved version={data.latest_approved} onView={() => setViewingId(data.latest_approved!.id)} />}
      {failedStep && (
        <div className="banner bad">
          <b>{data.title} step failed:</b> {failedStep.error}
          {data.can_review && <div style={{ marginTop: 6 }}><button className="small" disabled={busy !== null} onClick={retryStep}>Retry safely</button></div>}
        </div>
      )}

      <div className="grid two">
        <div className="card">
          <div className="card-header-row">
            <div>
              <h2 style={{ margin: 0 }}>{data.title}{shown.data ? ` · v${shown.data.version_number}` : ""}</h2>
              {shown.data && <span className="muted">{shown.data.change_summary} · {formatDate(shown.data.generated_at)}
                {!viewingLatest && <> · <button className="small" onClick={() => setViewingId(null)}>Back to latest</button></>}</span>}
            </div>
            <StatusBadge status={data.status} />
          </div>
          {working && <div className="banner info"><span className="spinner" /> Generating the {label.toLowerCase()} design…</div>}
          {!data.latest_version_id && !working && (
            <p className="muted">{data.can_generate ? `No ${label.toLowerCase()} design yet.`
              : "Available once the Jira plan is approved."}</p>)}
          {shown.data && (
            <DesignReview spec={shown.data.content as DesignSpec} figma={figmaView(shown.data)}
              selectable={viewingLatest && data.can_review} selected={selectedScreens}
              onToggle={(s) => setSelectedScreens((prev) => prev.includes(s) ? prev.filter((x) => x !== s) : [...prev, s])}
              canRender={viewingLatest && data.can_review} rendering={busy === "render"} onRender={rerender} />
          )}
        </div>

        <div>
          <div className="card">
            <h2>{label} design actions</h2>
            {!data.can_review && <div className="banner info">Only PM / designer can act on designs.</div>}
            <div className="actions">
              <button className="primary" disabled={!data.can_review || !data.can_generate || busy !== null} onClick={generate}>
                {busy === "generate" ? "Starting…" : latest ? `Generate new ${label} version` : `Generate ${label} Design`}
              </button>
            </div>

            <label htmlFor={`${designType}-feedback`} style={{ marginTop: 14 }}>{label} design feedback</label>
            <textarea id={`${designType}-feedback`} value={feedback} onChange={(e) => setFeedback(e.target.value)}
              placeholder={`What should change in the ${label.toLowerCase()} design?`} disabled={!data.can_review || !data.can_revise} />
            {selectedScreens.length > 0 && <p className="muted">Revision limited to: {selectedScreens.join(", ")}</p>}
            <div className="actions" style={{ marginTop: 8 }}>
              <button disabled={!data.can_review || !data.can_revise || busy !== null} onClick={revise}>
                {busy === "revise" ? "Starting…" : `Revise ${label} Design`}
              </button>
            </div>

            {pending && (
              <div className="section" style={{ marginTop: 14 }}>
                <h3>Review v{pending.version_number}</h3>
                {pending.generation_status !== "generated" && (
                  <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
                    <input type="checkbox" style={{ width: "auto" }} checked={allowSpecOnly} onChange={(e) => setAllowSpecOnly(e.target.checked)} />
                    Approve the specification without a Figma render
                  </label>)}
                <div className="actions">
                  <button className="ok" disabled={!data.can_review || busy !== null} onClick={() => approve(pending)}>
                    {busy === "approve" ? "Approving…" : `Approve v${pending.version_number}`}
                  </button>
                </div>
                <label htmlFor={`${designType}-reject`} style={{ marginTop: 10 }}>Reason for rejecting</label>
                <input id={`${designType}-reject`} value={rejectReason} onChange={(e) => setRejectReason(e.target.value)}
                  disabled={!data.can_review} />
                <div className="actions" style={{ marginTop: 8 }}>
                  <button className="danger" disabled={!data.can_review || busy !== null} onClick={() => reject(pending)}>
                    {busy === "reject" ? "Rejecting…" : `Reject v${pending.version_number}`}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <VersionTable title={`${label} design versions`} versions={data.versions} viewingId={shown.data?.id ?? null}
        onView={setViewingId} />
    </div>
  );
}

function LatestApproved({ version, onView }: { version: DesignVersion; onView: () => void }) {
  return (
    <div className="banner ok" style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
      <b>Latest approved: v{version.version_number}</b>
      <span>by {version.approved_by ?? "—"} · {formatDate(version.approved_at)}</span>
      {version.approved_without_figma_render && <span className="badge warn">specification only</span>}
      {version.figma_page_url && <a href={version.figma_page_url} target="_blank" rel="noreferrer">Open in Figma ↗</a>}
      <button className="small" onClick={onView}>View design</button>
    </div>
  );
}

const VERSION_TYPE: Record<DesignVersion["version_type"], string> = {
  initial: "Initial", revision: "Revision", manual_edit: "Manual edit",
};

function VersionTable({ title, versions, viewingId, onView }: {
  title: string; versions: DesignVersion[]; viewingId: string | null; onView: (id: string) => void;
}) {
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2>{title}</h2>
      {versions.length === 0 ? <p className="muted">No versions yet.</p> : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Version</th><th>Generated</th><th>Type</th><th>Status</th><th>Revision feedback</th><th>Figma</th><th /></tr>
            </thead>
            <tbody>
              {versions.map((v) => (
                <tr key={v.id} style={v.is_latest_approved ? { background: "color-mix(in srgb, var(--good) 7%, transparent)" } : undefined}>
                  <td><b>v{v.version_number}</b>{v.is_latest && <span className="badge" style={{ marginLeft: 6 }}>latest</span>}
                    {v.is_latest_approved && <span className="badge ok" style={{ marginLeft: 6 }}>approved ref.</span>}</td>
                  <td>{formatDate(v.generated_at)}<div className="muted">{v.created_by}</div></td>
                  <td>{VERSION_TYPE[v.version_type]}</td>
                  <td><StatusBadge status={v.approval_status} />
                    <div style={{ marginTop: 4 }}><StatusBadge status={v.generation_status} /></div></td>
                  <td>{v.revision_feedback.length ? <ul className="list">{v.revision_feedback.map((f) => <li key={f}>{f}</li>)}</ul>
                    : <span className="muted">—</span>}</td>
                  <td>{v.figma_page_url ? <a href={v.figma_page_url} target="_blank" rel="noreferrer">{v.figma_page_name ?? "Open"} ↗</a>
                    : <span className="muted">{v.generation_error ? "render failed" : "—"}</span>}</td>
                  <td><button className="small" disabled={viewingId === v.id} onClick={() => onView(v.id)}>
                    {viewingId === v.id ? "Viewing" : "View design"}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
