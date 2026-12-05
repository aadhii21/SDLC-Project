import { useState } from "react";
import { api } from "../api/client";
import type { ArtifactDetail, VersionFull } from "../api/types";
import { formatDate } from "../hooks";
import StatusBadge from "./StatusBadge";

/** Top-level field diff between a selected version and the current one. */
function diffFields(older: Record<string, unknown>, newer: Record<string, unknown>) {
  return [...new Set([...Object.keys(older), ...Object.keys(newer)])]
    .filter((key) => JSON.stringify(older[key]) !== JSON.stringify(newer[key]))
    .map((key) => ({ key, before: older[key], after: newer[key] }));
}

function short(value: unknown): string {
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 1);
  return text && text.length > 600 ? `${text.slice(0, 600)}…` : text ?? "";
}

export default function VersionHistory({ detail }: { detail: ArtifactDetail }) {
  const [selected, setSelected] = useState<VersionFull | null>(null);
  const current = detail.current;

  async function open(versionId: string) {
    setSelected(selected?.id === versionId ? null : await api.get<VersionFull>(
      `/api/artifacts/${detail.artifact.id}/versions/${versionId}`));
  }

  return (
    <div className="card">
      <h2>Version history</h2>
      <ul className="timeline">
        {detail.versions.map((v) => (
          <li key={v.id}>
            <div className="row">
              <span><b>v{v.version_number}</b> · {v.change_summary || v.source}</span>
              <span className="fixed"><StatusBadge status={v.status} /></span>
            </div>
            <div className="muted">{v.source.replace("_", " ")} by {v.created_by} · {formatDate(v.created_at)}</div>
            {current && v.id !== current.id && (
              <button className="small" style={{ marginTop: 4 }} onClick={() => open(v.id)}>
                {selected?.id === v.id ? "Hide changes" : "Compare with current"}
              </button>
            )}
            {selected?.id === v.id && current && (
              <div style={{ marginTop: 8 }}>
                {diffFields(selected.content, current.content).map((d) => (
                  <div key={d.key} className="section">
                    <div className="muted">{d.key}</div>
                    <pre className="diff-del" style={{ whiteSpace: "pre-wrap", margin: "4px 0" }}>{short(d.before)}</pre>
                    <pre className="diff-add" style={{ whiteSpace: "pre-wrap", margin: 0 }}>{short(d.after)}</pre>
                  </div>
                ))}
                {diffFields(selected.content, current.content).length === 0 && <p className="muted">Identical content.</p>}
              </div>
            )}
          </li>
        ))}
      </ul>
      <h3>Decisions</h3>
      <ul className="timeline">
        {detail.approvals.filter((a) => a.status !== "pending").map((a) => (
          <li key={a.id}>
            <StatusBadge status={a.status} /> v{a.revision_number} {a.decided_by ? `by ${a.decided_by}` : ""}
            <div className="muted">{formatDate(a.decided_at)}</div>
            {a.feedback && <p style={{ marginTop: 4 }}>“{a.feedback}”</p>}
          </li>
        ))}
      </ul>
    </div>
  );
}
