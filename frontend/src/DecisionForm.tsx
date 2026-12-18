import { useState } from "react";
import { ApiError, resumeRun } from "./api";

export function DecisionForm({ runId, onDecided }: { runId: string; onDecided: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function decide(decision: "approve" | "reject") {
    setBusy(true);
    setError("");
    try {
      await resumeRun(runId, decision, note.trim());
      onDecided();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError("This escalation was already decided or has expired, so your decision was not recorded.");
        onDecided(); // show what really happened
      } else {
        setError(`Could not send the decision: ${(err as Error).message}`);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      <label htmlFor="note" className="block text-sm font-medium">Note (optional)</label>
      <textarea
        id="note"
        value={note}
        onChange={(e) => setNote(e.target.value)}
        rows={2}
        placeholder="e.g. off-peak window"
        className="w-full rounded border border-slate-300 p-2 text-sm"
      />
      <div className="flex gap-2">
        <button disabled={busy} onClick={() => decide("approve")} className="rounded bg-green-700 px-4 py-2 text-sm text-white disabled:opacity-40">
          Approve
        </button>
        <button disabled={busy} onClick={() => decide("reject")} className="rounded bg-red-700 px-4 py-2 text-sm text-white disabled:opacity-40">
          Reject
        </button>
      </div>
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
    </div>
  );
}
