import { useState } from "react";
import { ApiError, api } from "../api/client";
import type { ArtifactDetail, Decision, Stage } from "../api/types";
import { useSession } from "../hooks";

/** One approval UI for every stage, driven entirely by the server's
 *  pending approval + the caller's role (stage.can_review). */
export default function ApprovalPanel({ featureId, stage, detail, onDecided, editing, onEdit, extra }: {
  featureId: string;
  stage: Stage;
  detail: ArtifactDetail;
  onDecided: () => void;
  editing: boolean;
  onEdit: () => void;
  extra?: { targetScreens?: string[]; allowSpecOnly?: boolean };
}) {
  const { notify } = useSession();
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState<Decision | null>(null);
  const pending = detail.artifact.pending_approval;

  if (!pending) {
    const last = detail.approvals.find((a) => a.status !== "superseded");
    return (
      <div className="card">
        <h2>Review</h2>
        <p className="subtle">
          {last ? <>Last decision: <b>{last.decision}</b> by {last.decided_by} on v{last.revision_number}.</> : "Nothing to review yet."}
        </p>
        {last?.external_reference?.approved_without_figma_render ? (
          <div className="banner warn">Approved as specification only — no Figma render existed for that version.</div>) : null}
      </div>
    );
  }

  async function decide(decision: Decision) {
    if ((decision === "changes_requested" || decision === "rejected") && !feedback.trim()) {
      notify("Please describe what should change (or why it is rejected).", true);
      return;
    }
    setBusy(decision);
    try {
      if (decision === "regenerate") {
        await api.post(`/api/features/${featureId}/stages/${stage.key}/regenerate`,
          { feedback, target_screens: extra?.targetScreens ?? [] });
      } else {
        await api.post(`/api/approvals/${pending!.id}/decision`, {
          decision, feedback, expected_version_id: detail.artifact.current_version_id,
          target_screens: extra?.targetScreens ?? [], allow_spec_only: extra?.allowSpecOnly ?? false,
        });
      }
      setFeedback("");
      notify(decision === "approved" ? "Approved." : decision === "rejected" ? "Rejected." : "Revision requested — regenerating.");
      onDecided();
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), true);
      if (e instanceof ApiError && e.isConflict) onDecided();
    } finally {
      setBusy(null);
    }
  }

  const disabled = !stage.can_review || busy !== null || editing;
  return (
    <div className="card">
      <h2>Review v{detail.current?.version_number}</h2>
      {!stage.can_review && <div className="banner info">Only {stage.reviewer_roles.join(" / ")} can decide on this stage. You can still comment.</div>}
      <label htmlFor="feedback">Feedback for the next revision</label>
      <textarea id="feedback" value={feedback} onChange={(e) => setFeedback(e.target.value)}
        placeholder="What should change? Required for Request changes / Reject." disabled={!stage.can_review} />
      {extra?.targetScreens && extra.targetScreens.length > 0 && (
        <p className="muted">Regeneration limited to: {extra.targetScreens.join(", ")}</p>)}
      <div className="actions" style={{ marginTop: 10 }}>
        <button className="ok" disabled={disabled} onClick={() => decide("approved")}>{busy === "approved" ? "Approving…" : "Approve"}</button>
        <button disabled={disabled} onClick={() => decide("changes_requested")}>Request changes</button>
        <button disabled={disabled} onClick={() => decide("regenerate")}>Regenerate</button>
        <button disabled={!stage.can_review || busy !== null} onClick={onEdit}>{editing ? "Editing…" : "Edit"}</button>
        <button className="danger" disabled={disabled} onClick={() => decide("rejected")}>Reject</button>
      </div>
    </div>
  );
}
