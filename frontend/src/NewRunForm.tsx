import { useState, type FormEvent } from "react";
import { createRun } from "./api";

export function NewRunForm({ onCreated }: { onCreated: (id: string) => void }) {
  const [question, setQuestion] = useState("");
  const [error, setError] = useState("");

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError("");
    try {
      onCreated((await createRun(question.trim())).id);
    } catch (err) {
      setError(`Could not start the run: ${(err as Error).message}`);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      <label htmlFor="question" className="block text-sm font-medium">New alert or question</label>
      <textarea
        id="question"
        value={question}
        onChange={(e) => setQuestion(e.target.value)}
        rows={3}
        placeholder="what is wrong with alert 123?"
        className="w-full rounded border border-slate-300 p-2 text-sm"
      />
      <button
        disabled={!question.trim()}
        className="rounded bg-slate-900 px-4 py-2 text-sm text-white disabled:opacity-40"
      >
        Start run
      </button>
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
    </form>
  );
}
