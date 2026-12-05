const TONE: Record<string, string> = {
  completed: "good", approved: "good", created: "good", active: "good",
  awaiting_approval: "accent", awaiting_review: "accent", submitted: "accent", waiting: "accent", pending_review: "accent",
  generated: "good",
  revision_requested: "warn", changes_requested: "warn", revision_in_progress: "warn", not_configured: "warn",
  generating: "teal", executing: "teal", in_progress: "teal", running: "teal", rendering: "teal",
  rejected: "bad", failed: "bad", blocked: "bad",
  superseded: "neutral", pending: "neutral", draft: "neutral", not_rendered: "neutral",
};

const LABEL: Record<string, string> = {
  awaiting_approval: "Awaiting approval", awaiting_review: "Awaiting review", revision_requested: "Revision requested",
  changes_requested: "Changes requested", revision_in_progress: "Revising", in_progress: "In progress",
  not_configured: "Not configured", waiting_external: "Waiting", completed: "Completed",
  pending_review: "Pending review", not_rendered: "Not rendered",
};

export const STATUS_TONE = TONE;

export default function StatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) return <span className="chip tone-neutral">—</span>;
  const label = LABEL[status] ?? status.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
  const busy = ["generating", "revision_in_progress", "executing", "rendering", "running"].includes(status);
  return <span className={`chip tone-${TONE[status] ?? "neutral"}`}>{busy && <span className="spinner" />}{label}</span>;
}
