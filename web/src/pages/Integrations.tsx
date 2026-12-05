import { api } from "../api/client";
import type { IntegrationStatus } from "../api/types";
import Icon from "../components/Icon";
import { useResource } from "../hooks";

type Tone = "good" | "bad" | "warn" | "neutral";
interface Row { key: string; icon: string; name: string; purpose: string; status: string; tone: Tone }

/** One line per integration: what it is for, and whether it is ready. */
function rows(s: IntegrationStatus): Row[] {
  const figma: [string, Tone] = !s.figma.authorized ? ["Not authorised", "bad"]
    : !s.figma.can_write ? ["No write access", "bad"]
    : !s.figma.target_file_key && !s.figma.plan_key_configured ? ["Missing file key", "bad"]
    : ["Connected", "good"];
  return [
    { key: "llm", icon: "sparkle", name: "AI model", purpose: "Writes the PRD, Jira plan and design spec.",
      status: s.llm.configured ? "Connected" : "Missing key", tone: s.llm.configured ? "good" : "bad" },
    { key: "jira", icon: "ticket", name: "Jira", purpose: "Creates the approved epic and tasks.",
      status: s.jira.configured ? `Connected · ${s.jira.transport.toUpperCase()}` : "Missing key", tone: s.jira.configured ? "good" : "bad" },
    { key: "figma", icon: "pen", name: "Figma", purpose: "Draws the approved design as editable frames.",
      status: figma[0], tone: figma[1] },
    { key: "repo", icon: "branch", name: "Bitbucket",
      purpose: "Reads app code for context; links branches and PRs to Jira.",
      status: s.repository.configured ? `Connected · ${s.repository.transport.toUpperCase()}` : "Missing key",
      tone: s.repository.configured ? "good" : "bad" },
    { key: "vector", icon: "database", name: "Vector search", purpose: "Finds similar past features faster (optional).",
      status: s.knowledge.enabled ? "Connected" : "Optional · off", tone: s.knowledge.enabled ? "good" : "neutral" },
    { key: "auth", icon: "lock", name: "Sign-in", purpose: "Controls who can edit and approve.",
      status: s.auth.dev_mode ? "Dev mode" : "Connected", tone: s.auth.dev_mode ? "warn" : "good" },
  ];
}

export default function Integrations() {
  const status = useResource(() => api.get<IntegrationStatus>("/api/integrations/status"), []);
  if (status.error) return <div className="banner bad">{status.error}</div>;
  if (!status.data) return <div className="empty"><span className="spinner" /></div>;
  const list = rows(status.data);
  const ready = list.filter((r) => r.tone === "good").length;

  return (
    <div className="card" style={{ maxWidth: 900 }}>
      <div className="card-header-row">
        <h2 className="card-title">Connections</h2>
        <span className="muted">{ready} of {list.length} connected</span>
      </div>
      {list.map((r) => (
        <div className="integration-row" key={r.key}>
          <span className={`kpi-icon tone-${r.tone === "neutral" ? "accent" : r.tone}`}><Icon name={r.icon} /></span>
          <span className="integration-name">{r.name}</span>
          <span className="integration-purpose">{r.purpose}</span>
          <span className={`chip tone-${r.tone}`}>{r.status}</span>
        </div>
      ))}
    </div>
  );
}
