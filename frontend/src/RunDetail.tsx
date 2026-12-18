import { useEffect, useState } from "react";
import { getRun, watchRun, type Run, type RunEvent } from "./api";
import { DecisionForm } from "./DecisionForm";
import { StatusBadge } from "./StatusBadge";
import { Timeline } from "./Timeline";
import { TimeLeft } from "./TimeLeft";

export function RunDetail({ id }: { id: string }) {
  const [run, setRun] = useState<Run>();
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [error, setError] = useState("");
  const [watch, setWatch] = useState(0); // bumped after a decision: reconnects the stream, which replays the history and follows the resumed run

  useEffect(() => {
    setEvents([]);
    const refresh = () => getRun(id).then(setRun).catch((e) => setError(e.message));
    refresh();
    return watchRun(id, (event) => {
      setEvents((all) => [...all, event]);
      if (event.type === "status") refresh(); // the answer or the escalation is only in the run record
    });
  }, [id, watch]);

  if (error) return <p role="alert" className="text-red-600">{error}</p>;
  if (!run) return <p className="text-sm text-slate-500">Loading...</p>;

  return (
    <div className="space-y-6">
      <div>
        <a href="#/" className="text-sm text-slate-500 hover:underline">&larr; All runs</a>
        <h2 className="mt-2 text-lg font-semibold">{run.question}</h2>
        <div className="mt-1 flex items-center gap-2 text-sm text-slate-500">
          <StatusBadge status={run.status} /> <span>run {run.id}</span>
        </div>
      </div>

      {run.status === "WAITING_HUMAN" && (
        <section className="space-y-3">
          <Notice>
            <p className="font-medium">
              Waiting for a human decision: {run.escalation?.reason}
              {run.expires_at && <> (<TimeLeft until={run.expires_at} />)</>}
            </p>
            {run.escalation?.summary && <p className="mt-2 whitespace-pre-wrap text-slate-700">{run.escalation.summary}</p>}
          </Notice>
          <DecisionForm runId={run.id} onDecided={() => setWatch((n) => n + 1)} />
        </section>
      )}
      {run.status === "EXPIRED" && (
        <Notice>No human answered in time, so the proposed action was not taken. This run is closed (read-only).</Notice>
      )}
      {run.decision && run.status !== "EXPIRED" && (
        <p className="text-sm">
          Human decision: <b>{run.decision.status}</b>
          {run.decision.decided_at && <> at {new Date(run.decision.decided_at).toLocaleString()}</>}
          {run.decision.note && <> &mdash; &ldquo;{run.decision.note}&rdquo;</>}
        </p>
      )}
      {run.status === "FAILED" && <p role="alert" className="text-sm text-red-600">Run failed: {run.error}</p>}

      <section>
        <h3 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Timeline</h3>
        <Timeline events={events} />
      </section>

      {run.status === "DONE" && (
        <section>
          <h3 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">Final report</h3>
          <pre className="whitespace-pre-wrap rounded-lg border border-slate-200 bg-white p-4 text-sm">{run.answer}</pre>
        </section>
      )}
    </div>
  );
}

const Notice = ({ children }: { children: React.ReactNode }) => (
  <div role="status" className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">{children}</div>
);
