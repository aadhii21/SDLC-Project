/** Editable list of strings (one textarea line per item). */
export default function ListEditor({ label, items, onChange, readOnly }: {
  label: string; items: string[]; onChange: (items: string[]) => void; readOnly?: boolean;
}) {
  if (readOnly) {
    return (
      <div className="section">
        <h3>{label}</h3>
        {items.length ? <ul className="list">{items.map((item, i) => <li key={i}>{item}</li>)}</ul>
          : <p className="muted">None</p>}
      </div>
    );
  }
  return (
    <div className="section">
      <label>{label} <span className="muted">(one per line)</span></label>
      <textarea value={items.join("\n")} rows={Math.max(3, items.length + 1)}
        onChange={(e) => onChange(e.target.value.split("\n").filter((line, i, all) => line.trim() || i < all.length - 1))} />
    </div>
  );
}
