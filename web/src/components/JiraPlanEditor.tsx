import type { JiraIssue } from "../api/types";
import ListEditor from "./ListEditor";

const PRIORITIES = ["Highest", "High", "Medium", "Low", "Lowest"];
const TEAMS = ["frontend", "backend", "android", "ios", "mobile", "qa", "integration", "design", "devops", "data"];

export interface JiraTask {
  item_key: string; title: string; description: string; scope: string[]; acceptance_criteria: string[];
  dependencies: string[]; priority: string; team: string; suggested_assignee: string; issue_type: string;
  labels: string[]; references: string[];
}
export interface JiraPlan {
  epic: { title: string; description: string; priority: string; labels: string[] };
  tasks: JiraTask[]; rationale: string; excluded_work: string[];
}

const NEW_TASK: JiraTask = {
  item_key: "", title: "", description: "", scope: [], acceptance_criteria: [], dependencies: [], priority: "Medium",
  team: "backend", suggested_assignee: "", issue_type: "Task", labels: [], references: [],
};

export default function JiraPlanEditor({ plan, editing, onChange, issues, warnings }: {
  plan: JiraPlan; editing: boolean; onChange: (plan: JiraPlan) => void; issues: JiraIssue[]; warnings: string[];
}) {
  const issueFor = (key: string) => issues.find((i) => i.plan_item_key === key);
  const setTask = (index: number, patch: Partial<JiraTask>) =>
    onChange({ ...plan, tasks: plan.tasks.map((t, i) => (i === index ? { ...t, ...patch } : t)) });
  const epicIssue = issueFor("epic");

  return (
    <div>
      {warnings.length > 0 && (
        <div className="banner warn"><b>Consistency check against the approved PRD:</b>
          <ul className="list">{warnings.map((w) => <li key={w}>{w}</li>)}</ul></div>)}
      <div className="section">
        <div className="row">
          <h3 style={{ margin: 0 }}>Epic</h3>
          {epicIssue && <IssueLink issue={epicIssue} />}
        </div>
        {editing ? (
          <>
            <label>Title</label>
            <input value={plan.epic.title} onChange={(e) => onChange({ ...plan, epic: { ...plan.epic, title: e.target.value } })} />
            <label>Description</label>
            <textarea value={plan.epic.description} onChange={(e) => onChange({ ...plan, epic: { ...plan.epic, description: e.target.value } })} />
            <label>Priority</label>
            <select value={plan.epic.priority} onChange={(e) => onChange({ ...plan, epic: { ...plan.epic, priority: e.target.value } })}>
              {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
            </select>
          </>
        ) : (
          <>
            <p><b>{plan.epic.title}</b> <span className="badge">{plan.epic.priority}</span></p>
            <p className="subtle">{plan.epic.description}</p>
          </>
        )}
      </div>

      <div className="section">
        <h3>Tasks ({plan.tasks.length})</h3>
        {plan.tasks.map((task, i) => {
          const issue = issueFor(task.item_key);
          return (
            <div className="task-card" key={task.item_key || `new-${i}`}>
              {editing ? (
                <>
                  <div className="row">
                    <input value={task.title} placeholder="Task title" onChange={(e) => setTask(i, { title: e.target.value })} aria-label="Task title" />
                    <button className="small fixed danger" onClick={() => onChange({ ...plan, tasks: plan.tasks.filter((_, j) => j !== i) })}>Remove</button>
                  </div>
                  <div className="row" style={{ marginTop: 6 }}>
                    <select value={task.team} onChange={(e) => setTask(i, { team: e.target.value })} aria-label="Team">
                      {TEAMS.map((t) => <option key={t}>{t}</option>)}
                    </select>
                    <select value={task.priority} onChange={(e) => setTask(i, { priority: e.target.value })} aria-label="Priority">
                      {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
                    </select>
                    <input value={task.suggested_assignee} placeholder="Assignee accountId (optional)"
                      onChange={(e) => setTask(i, { suggested_assignee: e.target.value })} aria-label="Assignee" />
                  </div>
                  <label>Description</label>
                  <textarea value={task.description} onChange={(e) => setTask(i, { description: e.target.value })} />
                  <ListEditor label="Scope" items={task.scope} onChange={(scope) => setTask(i, { scope })} />
                  <ListEditor label="Acceptance criteria" items={task.acceptance_criteria} onChange={(acceptance_criteria) => setTask(i, { acceptance_criteria })} />
                  <ListEditor label="Dependencies" items={task.dependencies} onChange={(dependencies) => setTask(i, { dependencies })} />
                </>
              ) : (
                <>
                  <div className="row">
                    <span><span className="muted">{task.item_key}</span> <b>{task.title}</b></span>
                    <span className="fixed pill-list">
                      <span className="badge info">{task.team}</span><span className="badge">{task.priority}</span>
                      {issue && <IssueLink issue={issue} />}
                    </span>
                  </div>
                  <p className="subtle" style={{ marginTop: 6 }}>{task.description}</p>
                  {task.acceptance_criteria.length > 0 && <ul className="list">{task.acceptance_criteria.map((c) => <li key={c}>{c}</li>)}</ul>}
                  {task.dependencies.length > 0 && <p className="muted">Depends on: {task.dependencies.join(", ")}</p>}
                  {task.suggested_assignee && <p className="muted">Assignee: {task.suggested_assignee}</p>}
                </>
              )}
            </div>
          );
        })}
        {editing && <button className="small" style={{ marginTop: 10 }} onClick={() => onChange({ ...plan, tasks: [...plan.tasks, { ...NEW_TASK }] })}>Add task</button>}
      </div>
      {!editing && plan.rationale && <div className="section"><h3>Rationale</h3><p className="subtle">{plan.rationale}</p></div>}
      {!editing && plan.excluded_work.length > 0 && (
        <div className="section"><h3>Deliberately excluded</h3><ul className="list">{plan.excluded_work.map((w) => <li key={w}>{w}</li>)}</ul></div>)}
    </div>
  );
}

function IssueLink({ issue }: { issue: JiraIssue }) {
  if (issue.status === "created" && issue.issue_url) return <a className="badge ok" href={issue.issue_url} target="_blank" rel="noreferrer">{issue.issue_key}</a>;
  if (issue.status === "failed") return <span className="badge bad" title={issue.error ?? ""}>creation failed</span>;
  return <span className="badge">pending</span>;
}
