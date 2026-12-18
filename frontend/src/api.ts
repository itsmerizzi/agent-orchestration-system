export type Status = "QUEUED" | "RUNNING" | "WAITING_HUMAN" | "DONE" | "FAILED" | "EXPIRED";

export interface Run {
  id: string;
  question: string;
  status: Status;
  step: string | null;
  created_at: string;
  updated_at: string;
  answer?: string;
  error?: string;
  escalation?: { reason?: string; [key: string]: unknown };
  decision?: { status: string; note: string };
}

// Events published by the worker, see backend/app/events.py
export type RunEvent =
  | { type: "status"; ts: string; status: Status }
  | { type: "agent"; ts: string; name: string }
  | { type: "tool"; ts: string; name: string; args: Record<string, unknown> };

export const FINAL: Status[] = ["DONE", "FAILED", "EXPIRED", "WAITING_HUMAN"];

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json();
}

export const createRun = (question: string) =>
  fetch("/api/runs", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ question }),
  }).then((r) => json<{ id: string; status: Status }>(r));

export const listRuns = () => fetch("/api/runs").then((r) => json<Run[]>(r));

export const getRun = (id: string) => fetch(`/api/runs/${id}`).then((r) => json<Run>(r));

/** Streams the events of a run; the server ends the stream in a final state. Returns a function that closes it. */
export function watchRun(id: string, onEvent: (e: RunEvent) => void): () => void {
  const source = new EventSource(`/api/runs/${id}/events`);
  for (const type of ["status", "agent", "tool"]) {
    source.addEventListener(type, (m) => {
      const event: RunEvent = JSON.parse((m as MessageEvent).data);
      onEvent(event);
      // close on a final status, otherwise EventSource would reconnect and replay the status
      if (event.type === "status" && FINAL.includes(event.status)) source.close();
    });
  }
  return () => source.close();
}
