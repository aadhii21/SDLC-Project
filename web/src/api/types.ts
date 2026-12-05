// Typed mirror of the backend contract (sdlc_platform/api/serializers.py).

export type FeatureStatus =
  | "draft" | "in_progress" | "awaiting_approval" | "revision_requested"
  | "rejected" | "failed" | "completed";

export type StageStatus =
  | "pending" | "generating" | "awaiting_review" | "revision_in_progress" | "approved"
  | "rejected" | "executing" | "waiting_external" | "failed" | "completed" | "blocked";

export type Decision = "approved" | "changes_requested" | "rejected" | "regenerate";

export interface Me { user_id: string; roles: string[] }

export interface FeatureSummary {
  id: string; key: string; title: string; status: FeatureStatus; current_stage: string | null;
  created_by: string; created_at: string; updated_at: string;
}

export interface Approval {
  id: string; stage: string; artifact_version_id: string; revision_number: number;
  status: string; decision: Decision | null; decided_by: string | null; feedback: string | null;
  external_reference: Record<string, unknown> | null; requested_at: string; decided_at: string | null;
}

export interface ArtifactBrief {
  id: string; stage: string; kind: string; title: string; status: string;
  current_version_id: string | null; approved_version_id: string | null;
  current_version_number: number | null; pending_approval: Approval | null;
}

export interface Stage {
  key: string; title: string; lane: string; status: StageStatus; detail: string | null; attempts: number;
  updated_at: string | null; reviewer_roles: string[]; can_review: boolean; artifact: ArtifactBrief | null;
}

export interface JiraIssue {
  id: string; plan_item_key: string; issue_type: string; summary: string; issue_key: string | null;
  issue_url: string | null; parent_issue_key: string | null; status: "pending" | "created" | "failed";
  error: string | null; attempts: number; artifact_version_id: string;
}

export interface FigmaFrame { screen: string; breakpoint: string; node_id: string; url: string }

export interface FigmaReference {
  id: string; artifact_version_id: string; design_type: DesignType | null;
  status: "pending" | "rendering" | "completed" | "failed" | "not_configured";
  file_key: string | null; file_url: string | null; page_url: string | null; page_name: string | null;
  page_node_id: string | null; frames: FigmaFrame[];
  screens: string[]; verified: boolean; warnings: string[]; notes: string; error: string | null;
  created_at: string; updated_at: string;
}

export interface Run {
  id: string; lane: string; status: "running" | "waiting" | "completed" | "failed" | "superseded";
  waiting_on: { kind: "approval" | "retry"; stage: string; error?: string; target?: string } | null;
  error: string | null; current_stage: string | null; updated_at: string;
}

export interface FeatureDetail {
  feature: FeatureSummary & { description: string; business_context: string; reference_links: string[] };
  stages: Stage[];
  run: Run | null;
  runs: Run[];
  attachments: { id: string; filename: string; size_bytes: number; redactions: number; has_text: boolean }[];
  jira_issues: JiraIssue[];
  figma_references: FigmaReference[];
  repository_links: { id: string; provider: string; repository: string; branch: string | null;
    pull_request_url: string | null; jira_issue_key: string | null }[];
  related_features: { feature_id: string; key: string; title: string; status: string; relation: string; score: number }[];
}

export interface VersionMeta {
  id: string; version_number: number; previous_version_id: string | null; source: string; status: string;
  created_by: string; change_summary: string; created_at: string;
}

export interface VersionFull extends VersionMeta {
  content: Record<string, any>;
  generation_context: Record<string, any>;
  evaluation: Record<string, any> | null;
}

export interface Comment {
  id: string; artifact_version_id: string; author: string; body: string; kind: string;
  anchor: string | null; promoted_document_id: string | null; created_at: string;
  pending?: boolean;
}

export interface ArtifactDetail {
  artifact: ArtifactBrief; current: VersionFull | null; versions: VersionMeta[];
  approvals: Approval[]; comments: Comment[];
}

export interface LogEntry {
  id: number; feature_id: string; feature_key?: string; run_id: string | null; stage: string | null;
  level: string; event: string; message: string; actor: string; created_at: string;
}

export interface Dashboard {
  counts: Record<"total" | "in_progress" | "awaiting_approval" | "approved" | "revision_requested" | "rejected" | "failed", number>;
  recent_features: FeatureSummary[];
  recent_activity: LogEntry[];
}

export interface KnowledgeDoc {
  id: string; domain: string; category: string; title: string; status: string; authoritative: boolean;
  effective_from: string | null; effective_to: string | null; superseded_by_id: string | null;
  source_version: string; feature_id: string | null; tags: string[]; redactions: number; indexed: boolean;
  created_by: string; created_at: string; excerpt?: string; content?: string; score?: number; retrieval?: string;
}

export interface IntegrationStatus {
  llm: { provider: string; configured: boolean };
  jira: { configured: boolean; transport: "mcp" | "rest"; project: string | null };
  figma: { configured: boolean; authorized: boolean | null; can_write: boolean; error?: string;
    target_file_key: string | null; plan_key_configured: boolean; design_system_files: string[]; tools?: string[] };
  repository: { provider: string; configured: boolean; transport: "mcp" | "rest"; write_enabled: boolean };
  knowledge: { enabled: boolean; reason: string | null };
  auth: { dev_mode: boolean };
  skills: string[];
}

// --- Web / mobile design tracks (sdlc_platform/services/designs.py) ---

export type DesignType = "web" | "mobile";

export type DesignApprovalStatus =
  | "pending_review" | "approved" | "rejected" | "changes_requested" | "superseded" | "draft";

export type DesignGenerationStatus = "generating" | "generated" | "failed" | "not_configured" | "not_rendered";

export interface DesignVersion {
  id: string; feature_id: string; design_type: DesignType; version_number: number;
  version_type: "initial" | "revision" | "manual_edit"; source: string; change_summary: string;
  generation_status: DesignGenerationStatus; generation_error: string | null;
  approval_status: DesignApprovalStatus; revision_feedback: string[]; decision_feedback: string | null;
  figma_file_url: string | null; figma_page_url: string | null; figma_page_id: string | null;
  figma_page_name: string | null; figma_verified: boolean;
  generated_at: string; created_by: string; approved_at: string | null; approved_by: string | null;
  approved_without_figma_render: boolean; is_latest: boolean; is_latest_approved: boolean;
}

export interface DesignVersionDetail extends DesignVersion {
  content: Record<string, any>; evaluation: Record<string, any> | null;
  frames: FigmaFrame[]; figma_warnings: string[];
}

export interface DesignTrackState {
  design_type: DesignType; stage: string; title: string; status: StageStatus; detail: string | null;
  artifact_id: string | null;
  run: { id: string; status: Run["status"]; waiting_on: Run["waiting_on"] } | null;
  can_review: boolean; can_generate: boolean; can_revise: boolean; pending_approval_id: string | null;
  latest_version_id: string | null; latest_approved_version_id: string | null;
  latest_approved: DesignVersion | null; versions: DesignVersion[];
}
