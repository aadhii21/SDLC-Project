import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Dashboard as DashboardData, FeatureSummary } from "../api/types";
import Icon from "../components/Icon";
import StatusBadge from "../components/StatusBadge";
import { formatDate, useResource } from "../hooks";

const KPIS: { key: keyof DashboardData["counts"]; label: string; icon: string; tone: string }[] = [
  { key: "total", label: "Total features", icon: "layers", tone: "accent" },
  { key: "in_progress", label: "In progress", icon: "clock", tone: "teal" },
  { key: "awaiting_approval", label: "Awaiting approval", icon: "edit", tone: "violet" },
  { key: "approved", label: "Approved", icon: "check", tone: "good" },
  { key: "revision_requested", label: "Revision requested", icon: "refresh", tone: "warn" },
  { key: "rejected", label: "Rejected", icon: "x", tone: "bad" },
];
const STACK = KPIS.filter((k) => k.key !== "total");
const STAGES = ["prd", "jira", "design"];
// Web and mobile design are separate stages on the server; one "design" dot here.
const dotStage = (stage: string | null) => (stage?.startsWith("design_") ? "design" : stage ?? "prd");
const FILTERS = ["all", "awaiting_approval", "in_progress", "revision_requested", "completed", "rejected", "failed"];

function StageDots({ feature }: { feature: FeatureSummary }) {
  const current = feature.current_stage === "done" ? 3 : Math.max(0, STAGES.indexOf(dotStage(feature.current_stage)));
  return (
    <div className="pipe-dots" title={`Stage ${Math.min(current + 1, 3)} of 3`}>
      {STAGES.map((s, i) => (
        <span key={s} className="pipe-dot" style={{ background: i < current ? "var(--good)"
          : i === current && feature.status !== "completed" ? "var(--accent)" : undefined }} />
      ))}
    </div>
  );
}

export default function Dashboard() {
  const navigate = useNavigate();
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const dashboard = useResource(() => api.get<DashboardData>("/api/dashboard"), []);
  const features = useResource(() => api.get<FeatureSummary[]>(
    `/api/features?${new URLSearchParams({ ...(filter !== "all" && { status: filter }), ...(query && { q: query }) })}`), [filter, query]);
  const data = dashboard.data;
  if (dashboard.error) return <div className="banner bad">{dashboard.error}</div>;
  if (!data) return <div className="empty"><span className="spinner" /></div>;
  const total = Math.max(1, STACK.reduce((sum, k) => sum + data.counts[k.key], 0));

  return (
    <div>
      <div className="kpi-row">
        {KPIS.map((k) => (
          <div className="kpi-tile" key={k.key}>
            <div className="kpi-tile-head"><span className={`kpi-icon tone-${k.tone}`}><Icon name={k.icon} /></span>{k.label}</div>
            <div className="kpi-value">{data.counts[k.key]}</div>
          </div>
        ))}
      </div>

      <div className="grid two">
        <div className="card">
          <div className="card-header-row">
            <h2 className="card-title">Features</h2>
            <div className="row" style={{ maxWidth: 420 }}>
              <input placeholder="Search title or key…" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search features" />
              <select className="fixed" style={{ width: 170 }} value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter by status">
                {FILTERS.map((f) => <option key={f} value={f}>{f === "all" ? "All statuses" : f.replace(/_/g, " ")}</option>)}
              </select>
            </div>
          </div>
          <div className="status-stack" aria-label="Status distribution">
            {STACK.map((k) => data.counts[k.key] > 0 && (
              <span key={k.key} title={`${k.label}: ${data.counts[k.key]}`}
                style={{ width: `${(100 * data.counts[k.key]) / total}%`, background: `var(--${k.tone === "accent" ? "accent" : k.tone === "violet" ? "violet" : k.tone})` }} />
            ))}
          </div>
          <div className="legend">{STACK.map((k) => (
            <span key={k.key}><i style={{ background: `var(--${k.tone})` }} />{k.label} {data.counts[k.key]}</span>))}</div>

          <div className="table-wrap" style={{ marginTop: 14 }}>
            <table>
              <thead><tr><th>Feature</th><th>Status</th><th>Progress</th><th>Updated</th></tr></thead>
              <tbody>
                {(features.data ?? []).map((f) => (
                  <tr key={f.id} style={{ cursor: "pointer" }} onClick={() => navigate(`/features/${f.id}`)}>
                    <td><Link to={`/features/${f.id}`} onClick={(e) => e.stopPropagation()}><b>{f.key}</b></Link> {f.title}
                      <div className="muted">by {f.created_by}</div></td>
                    <td><StatusBadge status={f.status} /></td>
                    <td><StageDots feature={f} /><div className="muted" style={{ marginTop: 4 }}>{f.current_stage === "done" ? "done" : f.current_stage ?? "—"}</div></td>
                    <td className="muted">{formatDate(f.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {features.data?.length === 0 && (
              <div className="empty">No features yet. <Link to="/features/new">Create the first one</Link>.</div>)}
          </div>
        </div>

        <div className="card">
          <h2 className="card-title">Recent activity</h2>
          <ul className="timeline">
            {data.recent_activity.length === 0 && <li className="muted">Nothing yet.</li>}
            {data.recent_activity.map((entry) => (
              <li key={entry.id}>
                <div className="row">
                  <Link className="fixed" to={`/features/${entry.feature_id}`}><b>{entry.feature_key}</b></Link>
                  <span className={`badge ${entry.level === "error" ? "bad" : entry.level === "warning" ? "warn" : ""}`} style={{ flex: "none" }}>{entry.event}</span>
                </div>
                <div style={{ marginTop: 3 }}>{entry.message}</div>
                <div className="muted">{entry.actor} · {formatDate(entry.created_at)}</div>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}
