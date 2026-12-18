import { useEffect, useState } from "react";
import { listRuns, type Run } from "./api";
import { TimeLeft } from "./TimeLeft";

/** The queue of escalations: runs paused in WAITING_HUMAN. */
export function PendingList() {
  const [runs, setRuns] = useState<Run[]>([]);

  useEffect(() => {
    const load = () => listRuns("WAITING_HUMAN").then(setRuns).catch(() => {});
    load();
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, []);

  return (
    <section>
      <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Waiting for a human ({runs.length})</h2>
      {runs.length === 0 ? (
        <p className="text-sm text-slate-500">Nothing pending.</p>
      ) : (
        <ul className="divide-y divide-amber-200 rounded-lg border border-amber-300 bg-amber-50">
          {runs.map((r) => (
            <li key={r.id}>
              <a href={`#/runs/${r.id}`} className="block space-y-1 p-3 hover:bg-amber-100">
                <div className="flex items-center justify-between gap-4 text-sm">
                  <span className="font-medium">
                    {r.escalation?.action ? `${r.escalation.action.action} ${r.escalation.action.service}` : "no action proposed"}
                  </span>
                  {r.expires_at && <span className="shrink-0 text-xs text-amber-900"><TimeLeft until={r.expires_at} /></span>}
                </div>
                <p className="text-sm text-amber-900">{r.escalation?.reason}</p>
                <p className="line-clamp-2 text-xs text-slate-600">{r.escalation?.summary}</p>
              </a>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
