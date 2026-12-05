import ListEditor from "./ListEditor";

type Basis = "evidence" | "assumption" | "unknown";
interface Requirement { id: string; text: string; priority: string; basis: Basis; source_refs: string[] }
interface Statement { text: string; basis: Basis; source_refs: string[] }
export type Prd = Record<string, any> & {
  title: string; summary: string; problem_statement: string; business_objective: string;
  functional_requirements: Requirement[]; non_functional_requirements: Requirement[]; business_rules: Statement[];
  impact: Record<string, string[]>;
};

const TEXT_FIELDS: [keyof Prd, string][] = [
  ["summary", "Summary"], ["problem_statement", "Problem statement"], ["business_objective", "Business objective"],
];
const LIST_FIELDS: [string, string][] = [
  ["scope", "Scope"], ["out_of_scope", "Out of scope"], ["acceptance_criteria", "Acceptance criteria"],
  ["positive_scenarios", "Positive scenarios"], ["negative_scenarios", "Negative scenarios"], ["edge_cases", "Edge cases"],
  ["assumptions", "Assumptions"], ["risks", "Risks"], ["open_questions", "Open questions"],
];
const IMPACT: [string, string][] = [
  ["api", "API"], ["database", "Database"], ["frontend", "Frontend"], ["backend", "Backend"],
  ["android", "Flutter Android"], ["ios", "Flutter iOS"],
];

function BasisBadge({ basis, refs }: { basis: Basis; refs: string[] }) {
  const tone = basis === "evidence" ? "ok" : basis === "assumption" ? "warn" : "bad";
  return <span className={`badge ${tone}`} title={refs.join(", ")}>{basis}{refs.length ? ` · ${refs.join(", ")}` : ""}</span>;
}

function Requirements({ label, items, editing, onChange }: {
  label: string; items: Requirement[]; editing: boolean; onChange: (items: Requirement[]) => void;
}) {
  const update = (i: number, patch: Partial<Requirement>) => onChange(items.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="section">
      <h3>{label}</h3>
      {items.length === 0 && <p className="muted">None</p>}
      {items.map((r, i) => editing ? (
        <div key={i} className="row" style={{ marginBottom: 6 }}>
          <input className="fixed" style={{ width: 80 }} value={r.id} onChange={(e) => update(i, { id: e.target.value })} aria-label="Requirement id" />
          <select className="fixed" style={{ width: 100 }} value={r.priority} onChange={(e) => update(i, { priority: e.target.value })} aria-label="Priority">
            <option>must</option><option>should</option><option>could</option>
          </select>
          <input value={r.text} onChange={(e) => update(i, { text: e.target.value })} aria-label="Requirement text" />
          <button className="small fixed danger" onClick={() => onChange(items.filter((_, j) => j !== i))}>Remove</button>
        </div>
      ) : (
        <p key={i}><b>{r.id}</b> <span className="badge">{r.priority}</span> {r.text} <BasisBadge basis={r.basis} refs={r.source_refs} /></p>
      ))}
      {editing && <button className="small" onClick={() => onChange([...items, {
        id: `${label.startsWith("Non") ? "NFR" : "FR"}-${items.length + 1}`, text: "", priority: "must", basis: "assumption", source_refs: [] }])}>
        Add requirement</button>}
    </div>
  );
}

export default function PrdEditor({ prd, editing, onChange }: { prd: Prd; editing: boolean; onChange: (prd: Prd) => void }) {
  const set = (patch: Partial<Prd>) => onChange({ ...prd, ...patch });
  return (
    <div>
      {editing ? (
        <>
          <label>Title</label>
          <input value={prd.title} onChange={(e) => set({ title: e.target.value })} />
          {TEXT_FIELDS.map(([key, label]) => (
            <div key={String(key)}>
              <label>{label}</label>
              <textarea value={prd[key] as string} onChange={(e) => set({ [key]: e.target.value } as Partial<Prd>)} />
            </div>
          ))}
        </>
      ) : (
        <>
          <h2 style={{ fontSize: 18 }}>{prd.title}</h2>
          <p>{prd.summary}</p>
          {TEXT_FIELDS.slice(1).map(([key, label]) => (
            <div className="section" key={String(key)}><h3>{label}</h3><p>{prd[key] as string}</p></div>
          ))}
        </>
      )}

      <Requirements label="Functional requirements" items={prd.functional_requirements ?? []} editing={editing}
        onChange={(items) => set({ functional_requirements: items })} />
      <Requirements label="Non-functional requirements" items={prd.non_functional_requirements ?? []} editing={editing}
        onChange={(items) => set({ non_functional_requirements: items })} />

      <div className="section">
        <h3>Business rules</h3>
        {(prd.business_rules ?? []).length === 0 && <p className="muted">None</p>}
        {(prd.business_rules ?? []).map((rule, i) => editing ? (
          <div key={i} className="row" style={{ marginBottom: 6 }}>
            <input value={rule.text} aria-label="Business rule"
              onChange={(e) => set({ business_rules: prd.business_rules.map((r, j) => j === i ? { ...r, text: e.target.value } : r) })} />
            <select className="fixed" style={{ width: 130 }} value={rule.basis} aria-label="Basis"
              onChange={(e) => set({ business_rules: prd.business_rules.map((r, j) => j === i ? { ...r, basis: e.target.value as Basis } : r) })}>
              <option value="evidence">evidence</option><option value="assumption">assumption</option><option value="unknown">unknown</option>
            </select>
            <button className="small fixed danger" onClick={() => set({ business_rules: prd.business_rules.filter((_, j) => j !== i) })}>Remove</button>
          </div>
        ) : (
          <p key={i}>{rule.text} <BasisBadge basis={rule.basis} refs={rule.source_refs} /></p>
        ))}
        {editing && <button className="small" onClick={() => set({ business_rules: [...(prd.business_rules ?? []),
          { text: "", basis: "unknown", source_refs: [] }] })}>Add rule</button>}
      </div>

      <div className="section">
        <h3>Impact analysis</h3>
        {IMPACT.map(([key, label]) => editing ? (
          <ListEditor key={key} label={label} items={prd.impact?.[key] ?? []}
            onChange={(items) => set({ impact: { ...prd.impact, [key]: items } })} />
        ) : (
          <p key={key}><b>{label}:</b> {(prd.impact?.[key] ?? []).join("; ") || <span className="muted">not affected</span>}</p>
        ))}
      </div>

      {LIST_FIELDS.map(([key, label]) => (
        <ListEditor key={key} label={label} items={prd[key] ?? []} readOnly={!editing} onChange={(items) => set({ [key]: items })} />
      ))}

      {!editing && (prd.dependencies ?? []).length > 0 && (
        <div className="section"><h3>Dependencies</h3>
          <ul className="list">{prd.dependencies.map((d: { name: string; type: string; description: string }, i: number) => (
            <li key={i}><b>{d.name}</b> <span className="badge">{d.type}</span> {d.description}</li>))}</ul>
        </div>
      )}
      {!editing && (prd.evidence_used ?? []).length > 0 && (
        <div className="section"><h3>Evidence used</h3>
          <ul className="list">{prd.evidence_used.map((e: { ref: string; title: string; how_used: string }) => (
            <li key={e.ref}><b>{e.ref}</b> {e.title} — <span className="subtle">{e.how_used}</span></li>))}</ul>
        </div>
      )}
    </div>
  );
}
