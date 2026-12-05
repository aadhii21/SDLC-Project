import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api } from "../api/client";
import Icon from "../components/Icon";
import { useSession } from "../hooks";

const ACCEPT = ".md,.txt,.csv,.json,.yaml,.yml,.html,.xml,.pdf,.docx,.png,.jpg,.jpeg";

export default function NewFeature() {
  const navigate = useNavigate();
  const { notify } = useSession();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [context, setContext] = useState("");
  const [links, setLinks] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const linkList = links.split("\n").map((l) => l.trim()).filter(Boolean);
  const valid = title.trim().length >= 5 && description.trim().length >= 20;

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      // Create without starting so attachments are in place before the PRD is generated.
      const created = await api.post<{ id: string }>("/api/features", {
        title, description, business_context: context, reference_links: linkList, start: false,
      });
      for (const file of files) {
        const form = new FormData();
        form.append("file", file);
        await api.upload(`/api/features/${created.id}/attachments`, form);
      }
      await api.post(`/api/features/${created.id}/start`);
      notify("Feature submitted — generating the PRD.");
      navigate(`/features/${created.id}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid two">
      <div className="card">
        <h2 className="card-title">Describe the feature</h2>
        {error && <div className="banner bad">{error}</div>}
        <label htmlFor="title">Feature title</label>
        <input id="title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. SIP pause and resume" maxLength={300} />
        <label htmlFor="description">Description</label>
        <textarea id="description" rows={7} value={description} onChange={(e) => setDescription(e.target.value)}
          placeholder="What should users be able to do, and why? Include exact wording, options or steps you already know." />
        <div className="hint">{description.trim().length < 20 ? `${20 - description.trim().length} more characters needed` : "Exact wording, option lists and numbered steps are carried into the PRD verbatim."}</div>
        <label htmlFor="context">Business context</label>
        <textarea id="context" rows={4} value={context} onChange={(e) => setContext(e.target.value)}
          placeholder="Goals, metrics, constraints, regulatory notes, affected teams…" />
        <label htmlFor="links">Reference links <span className="muted">(one per line)</span></label>
        <textarea id="links" rows={2} value={links} onChange={(e) => setLinks(e.target.value)} placeholder="https://…" />
        <label htmlFor="files">Supporting documents</label>
        <input id="files" type="file" multiple accept={ACCEPT} onChange={(e) => setFiles(Array.from(e.target.files ?? []))} />
        {files.length > 0 && <div className="hint">{files.map((f) => f.name).join(", ")}</div>}
        <div className="actions" style={{ marginTop: 18 }}>
          <button className="primary" disabled={!valid || busy} onClick={submit}>
            {busy ? <><span className="spinner" /> Submitting…</> : <><Icon name="check" />Submit &amp; start workflow</>}
          </button>
        </div>
      </div>
      <div className="card">
        <h2 className="card-title">What happens next</h2>
        <ol className="list">
          <li><b>PRD</b> — generated from your request plus application knowledge, similar past features and approved decisions. Every rule is labelled evidence / assumption / unknown.</li>
          <li><b>Your review</b> — edit directly, comment, request changes, regenerate or approve. Every change is a new version.</li>
          <li><b>Jira plan</b> — an editable epic + tasks preview. Nothing is created in Jira until it is approved.</li>
          <li><b>Figma design</b> — generated from the approved PRD and plan using the existing design system, rendered as editable frames.</li>
        </ol>
        <p className="muted" style={{ marginTop: 10 }}>Sensitive values (PAN, account numbers, phone numbers, passwords) are redacted from text before it is stored or sent to the model.</p>
      </div>
    </div>
  );
}
