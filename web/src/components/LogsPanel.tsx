import type { LogEntry } from "../api/types";
import { formatDate } from "../hooks";

export default function LogsPanel({ logs }: { logs: LogEntry[] }) {
  if (!logs.length) return <div className="empty">No activity yet.</div>;
  return (
    <table>
      <thead><tr><th>Time</th><th>Stage</th><th>Event</th><th>Message</th><th>Actor</th></tr></thead>
      <tbody>
        {logs.map((entry) => (
          <tr key={entry.id}>
            <td className="muted" style={{ whiteSpace: "nowrap" }}>{formatDate(entry.created_at)}</td>
            <td>{entry.stage ?? "—"}</td>
            <td><span className={`badge ${entry.level === "error" ? "bad" : entry.level === "warning" ? "warn" : ""}`}>{entry.event}</span></td>
            <td style={{ wordBreak: "break-word" }}>{entry.message}</td>
            <td className="muted">{entry.actor}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
