import { useState } from "react";
import { ApiError, api } from "../api/client";
import type { KnowledgeDoc } from "../api/types";
import Icon from "../components/Icon";
import StatusBadge from "../components/StatusBadge";
import { formatDate, useResource, useSession } from "../hooks";

const APP_CATEGORIES = ["business_rule", "regulatory", "architecture", "module", "api", "database", "workflow",
  "design_system", "standard", "qa", "general"];

export default function Knowledge() {
  const { notify, me } = useSession();
  const [domain, setDomain] = useState("application");
  const [status, setStatus] = useState("active");
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<KnowledgeDoc[] | null>(null);
  const [open, setOpen] = useState<KnowledgeDoc | null>(null);
  const [form, setForm] = useState({ title: "", category: "business_rule", content: "" });
  const docs = useResource(() => api.get<KnowledgeDoc[]>(`/api/knowledge/documents?domain=${domain}&status=${status}`), [domain, status]);
  const canEdit = me?.roles.some((r) => ["pm", "tech_lead", "designer", "admin"].includes(r));

  async function runSearch() {
    if (search.trim().length < 2) { setResults(null); return; }
    setResults(await api.post<KnowledgeDoc[]>("/api/knowledge/search", { query: search, domain, include_historical: domain === "feature_history" }));
  }

  async function add() {
    try {
      await api.post("/api/knowledge/documents", { domain: "application", ...form, authoritative: true });
      setForm({ title: "", category: form.category, content: "" });
      notify("Knowledge added.");
      docs.reload();
    } catch (e) { notify(e instanceof ApiError ? e.message : String(e), true); }
  }

  async function upload(file: File) {
    const data = new FormData();
    data.append("file", file);
    data.append("category", form.category);
    data.append("domain", "application");
    try {
      await api.upload("/api/knowledge/upload", data);
      notify(`${file.name} ingested.`);
      docs.reload();
    } catch (e) { notify(e instanceof ApiError ? e.message : String(e), true); }
  }

  async function ingestDefaults() {
    try {
      const result = await api.post<{ documents: number; vector: { enabled: boolean } }>("/api/knowledge/ingest-defaults");
      notify(`${result.documents} documents indexed (${result.vector.enabled ? "vector + keyword" : "keyword"} retrieval).`);
      docs.reload();
    } catch (e) { notify(e instanceof ApiError ? e.message : String(e), true); }
  }

  async function supersede(doc: KnowledgeDoc) {
    if (!window.confirm(`Mark “${doc.title}” as superseded? It stays in history but is no longer used for generation.`)) return;
    try { await api.post(`/api/knowledge/documents/${doc.id}/supersede`, {}); docs.reload(); setOpen(null); }
    catch (e) { notify(e instanceof ApiError ? e.message : String(e), true); }
  }

  const list = results ?? docs.data ?? [];
  return (
    <div className="grid two">
      <div className="card">
        <div className="card-header-row">
          <h2 className="card-title">{domain === "application" ? "Application knowledge" : "Feature history"}</h2>
          <div className="row" style={{ flex: "none" }}>
            <select className="fixed" style={{ width: "auto" }} value={domain} onChange={(e) => { setDomain(e.target.value); setResults(null); }} aria-label="Domain">
              <option value="application">Application</option><option value="feature_history">Feature history</option>
            </select>
            <select className="fixed" style={{ width: "auto" }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
              <option value="active">Active</option><option value="superseded">Superseded</option><option value="rejected">Rejected</option><option value="all">All</option>
            </select>
          </div>
        </div>
        <div className="row" style={{ marginBottom: 12 }}>
          <input placeholder="Test retrieval: e.g. SIP cancellation cut-off" value={search} onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && runSearch()} aria-label="Search knowledge" />
          <button className="fixed" onClick={runSearch}><Icon name="search" />Search</button>
          {results && <button className="fixed" onClick={() => { setResults(null); setSearch(""); }}>Clear</button>}
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Title</th><th>Category</th><th>Authority</th><th>Status</th><th>{results ? "Score" : "Effective"}</th></tr></thead>
            <tbody>
              {list.map((d) => (
                <tr key={d.id} style={{ cursor: "pointer" }} onClick={async () => setOpen(await api.get<KnowledgeDoc>(`/api/knowledge/documents/${d.id}`))}>
                  <td><b>{d.title}</b>{d.redactions > 0 && <span className="badge warn" style={{ marginLeft: 6 }}>{d.redactions} redacted</span>}
                    <div className="muted">{(d.excerpt ?? "").slice(0, 120)}</div></td>
                  <td><span className="badge">{d.category.replace(/_/g, " ")}</span></td>
                  <td>{d.authoritative ? <span className="badge ok">authoritative</span> : <span className="badge">historical</span>}</td>
                  <td><StatusBadge status={d.status} /></td>
                  <td className="muted">{results ? `${d.score} · ${d.retrieval}` : formatDate(d.effective_from)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {list.length === 0 && <div className="empty">No documents. {canEdit && domain === "application" && <button className="small" onClick={ingestDefaults}>Load default standards</button>}</div>}
        </div>
      </div>

      <div>
        {open ? (
          <div className="card">
            <div className="card-header-row"><h2 className="card-title">{open.title}</h2><button className="small" onClick={() => setOpen(null)}><Icon name="x" /></button></div>
            <div className="chips" style={{ marginBottom: 8 }}><StatusBadge status={open.status} /><span className="badge">{open.category}</span><span className="badge">v{open.source_version}</span></div>
            <pre style={{ whiteSpace: "pre-wrap", maxHeight: 420, overflow: "auto" }}>{open.content}</pre>
            {canEdit && open.status === "active" && <button className="small danger" onClick={() => supersede(open)}>Mark superseded</button>}
          </div>
        ) : canEdit && (
          <div className="card">
            <h2 className="card-title">Add application knowledge</h2>
            <label>Category</label>
            <select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>
              {APP_CATEGORIES.map((c) => <option key={c} value={c}>{c.replace(/_/g, " ")}</option>)}
            </select>
            <label>Title</label>
            <input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} placeholder="e.g. SIP modification cut-off" />
            <label>Content</label>
            <textarea rows={7} value={form.content} onChange={(e) => setForm({ ...form, content: e.target.value })}
              placeholder="Confirmed rule, API contract, schema notes…" />
            <div className="actions" style={{ marginTop: 10 }}>
              <button className="primary" disabled={form.title.length < 3 || form.content.length < 10} onClick={add}>Add</button>
              <label className="btn" style={{ margin: 0 }}><Icon name="upload" />Upload file
                <input type="file" accept=".md,.txt,.json,.yaml,.yml,.csv,.sql" style={{ display: "none" }}
                  onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} /></label>
            </div>
            <p className="muted" style={{ marginTop: 10 }}>Re-adding a source with changed content creates a new version and marks the old one superseded. Customer identifiers are redacted automatically.</p>
          </div>
        )}
      </div>
    </div>
  );
}
