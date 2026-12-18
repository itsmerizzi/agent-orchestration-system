export type Status = "QUEUED" | "RUNNING" | "WAITING_HUMAN" | "DONE" | "FAILED" | "EXPIRED";

export interface Decision {
  status: string; // approved | rejected | expired
  note: string;
  decided_at?: string;
}

export interface Run {
  id: string;
  question: string;
  status: Status;
  step: string | null;
  created_at: string;
  updated_at: string;
  answer?: string;
  error?: string;
  escalation?: { reason?: string; action?: { action: string; service: string | null } | null; summary?: string };
  expires_at?: string; // deadline for a human answer while WAITING_HUMAN
  decision?: Decision;
}

// Events published by the worker, see backend/app/events.py
export type RunEvent =
  | { type: "status"; ts: string; status: Status }
  | { type: "agent"; ts: string; name: string }
  | { type: "tool"; ts: string; name: string; args: Record<string, unknown> }
  | ({ type: "decision"; ts: string } & Decision);

export class ApiError extends Error {
  constructor(public status: number, statusText: string) {
    super(`${status} ${statusText}`);
  }
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.json();
}

export const createRun = (question: string) =>
  fetch("/api/runs", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ question }),
  }).then((r) => json<{ id: string; status: Status }>(r));

export const listRuns = (status?: Status) =>
  fetch(status ? `/api/runs?status=${status}` : "/api/runs").then((r) => json<Run[]>(r));

export const getRun = (id: string) => fetch(`/api/runs/${id}`).then((r) => json<Run>(r));

export const resumeRun = (id: string, decision: "approve" | "reject", note: string) =>
  fetch(`/api/runs/${id}/resume`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ decision, note }),
  }).then((r) => json<{ id: string; status: Status }>(r));

/** Streams the whole history of a run, then follows it live. The server sends `end` in a final state; the stream is then closed. */
export function watchRun(id: string, onEvent: (e: RunEvent) => void): () => void {
  const source = new EventSource(`/api/runs/${id}/events`);
  for (const type of ["status", "agent", "tool", "decision"]) {
    source.addEventListener(type, (m) => onEvent(JSON.parse((m as MessageEvent).data)));
  }
  // closing here keeps EventSource from reconnecting (and replaying everything) after the server ended the stream
  source.addEventListener("end", () => source.close());
  return () => source.close();
}
