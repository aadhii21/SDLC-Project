import { useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type { ArtifactDetail, Comment } from "../api/types";
import { formatDate, useSession } from "../hooks";

/** Comments with optimistic append: the comment shows immediately and is
 *  replaced by the server copy (or rolled back) when the request settles. */
export default function CommentsPanel({ detail, canPromote }: { detail: ArtifactDetail; canPromote: boolean }) {
  const { me, notify } = useSession();
  const [comments, setComments] = useState<Comment[]>(detail.comments);
  const [body, setBody] = useState("");
  const [kind, setKind] = useState<"comment" | "change_request">("change_request");
  const [anchor, setAnchor] = useState("");

  useEffect(() => setComments(detail.comments), [detail.comments]);

  async function submit() {
    const text = body.trim();
    if (!text) return;
    const optimistic: Comment = {
      id: `tmp-${Date.now()}`, artifact_version_id: detail.artifact.current_version_id ?? "", author: me?.user_id ?? "",
      body: text, kind, anchor: anchor || null, promoted_document_id: null, created_at: new Date().toISOString(), pending: true,
    };
    setComments((prev) => [...prev, optimistic]);
    setBody("");
    try {
      const saved = await api.post<Comment>(`/api/artifacts/${detail.artifact.id}/comments`, { body: text, kind, anchor: anchor || null });
      setComments((prev) => prev.map((c) => (c.id === optimistic.id ? saved : c)));
    } catch (e) {
      setComments((prev) => prev.filter((c) => c.id !== optimistic.id));
      setBody(text);
      notify(e instanceof ApiError ? e.message : String(e), true);
    }
  }

  async function promote(comment: Comment) {
    const title = window.prompt("Title for the reusable rule/decision:", comment.body.slice(0, 80));
    if (!title) return;
    const target = window.confirm("Promote as an application BUSINESS RULE?\n(Cancel = record as an approved product decision)")
      ? "business_rule" : "decision";
    try {
      const doc = await api.post<{ id: string }>(`/api/comments/${comment.id}/promote`, { target, title });
      setComments((prev) => prev.map((c) => (c.id === comment.id ? { ...c, promoted_document_id: doc.id } : c)));
      notify("Promoted to reusable knowledge.");
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), true);
    }
  }

  return (
    <div className="card">
      <h2>Comments &amp; change requests</h2>
      <ul className="timeline">
        {comments.length === 0 && <li className="muted">No comments yet.</li>}
        {comments.map((c) => (
          <li key={c.id} style={{ opacity: c.pending ? 0.6 : 1 }}>
            <div className="row">
              <span><b>{c.author}</b> <span className="muted">{c.kind.replace("_", " ")}{c.anchor ? ` · ${c.anchor}` : ""}</span></span>
              {canPromote && !c.pending && !c.promoted_document_id && c.kind !== "comment" && (
                <button className="small fixed" onClick={() => promote(c)} title="Confirm this correction as reusable knowledge">Promote</button>)}
              {c.promoted_document_id && <span className="badge ok fixed">Promoted</span>}
            </div>
            <p style={{ margin: "4px 0 0" }}>{c.body}</p>
            <div className="muted">{c.pending ? "Sending…" : formatDate(c.created_at)}</div>
          </li>
        ))}
      </ul>
      <div className="row" style={{ marginTop: 8 }}>
        <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)} aria-label="Comment type">
          <option value="change_request">Change request</option>
          <option value="comment">Comment</option>
        </select>
        <input value={anchor} onChange={(e) => setAnchor(e.target.value)} placeholder="Section (optional), e.g. business_rules" />
      </div>
      <textarea style={{ marginTop: 8 }} value={body} onChange={(e) => setBody(e.target.value)} placeholder="Write a comment…" />
      <div className="actions" style={{ marginTop: 8 }}>
        <button onClick={submit} disabled={!body.trim()}>Add</button>
      </div>
      <p className="muted" style={{ marginTop: 8 }}>
        Change requests feed the next revision. Feedback becomes reusable knowledge only when explicitly promoted.
      </p>
    </div>
  );
}
