import { useEffect, useState } from "react";
import { listRuns, type Run } from "./api";
import { StatusBadge } from "./StatusBadge";

export function RunList() {
  const [runs, setRuns] = useState<Run[]>([]);

  useEffect(() => {
    const load = () => listRuns().then(setRuns).catch(() => {});
    load();
    const timer = setInterval(load, 3000); // polling is enough for a list; the detail page streams
    return () => clearInterval(timer);
  }, []);

  if (runs.length === 0) return <p className="text-sm text-slate-500">No runs yet.</p>;
  return (
    <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
      {runs.map((r) => (
        <li key={r.id}>
          <a href={`#/runs/${r.id}`} className="flex items-center justify-between gap-4 p-3 hover:bg-slate-50">
            <span className="truncate text-sm">{r.question}</span>
            <span className="flex shrink-0 items-center gap-3">
              <time className="text-xs text-slate-400">{new Date(r.created_at).toLocaleString()}</time>
              <StatusBadge status={r.status} />
            </span>
          </a>
        </li>
      ))}
    </ul>
  );
}
