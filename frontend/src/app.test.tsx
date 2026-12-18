import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import type { RunEvent } from "./api";
import { DecisionForm } from "./DecisionForm";
import { NewRunForm } from "./NewRunForm";
import { PendingList } from "./PendingList";
import { Timeline } from "./Timeline";

afterEach(() => {
  cleanup(); // vitest has no globals, so Testing Library does not unmount by itself
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test("the timeline renders events in order", () => {
  const events: RunEvent[] = [
    { type: "status", ts: "2026-01-01T10:00:00Z", status: "RUNNING" },
    { type: "agent", ts: "2026-01-01T10:00:01Z", name: "supervisor" },
    { type: "agent", ts: "2026-01-01T10:00:02Z", name: "logs" },
    { type: "tool", ts: "2026-01-01T10:00:03Z", name: "get_alert", args: { alert_id: 123 } },
  ];
  render(<Timeline events={events} />);
  const items = screen.getAllByRole("listitem").map((li) => li.textContent);
  expect(items[0]).toContain("RUNNING");
  expect(items[1]).toContain("supervisor");
  expect(items[2]).toContain("logs");
  expect(items[3]).toContain("get_alert");
  expect(items[3]).toContain('{"alert_id":123}');
});

test("the form posts the question and reports the new run id", async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: "r1", status: "QUEUED" }), { status: 202 }));
  vi.stubGlobal("fetch", fetchMock);
  const onCreated = vi.fn();
  render(<NewRunForm onCreated={onCreated} />);

  await userEvent.type(screen.getByLabelText(/new alert/i), "what is wrong with alert 123?");
  await userEvent.click(screen.getByRole("button", { name: /start run/i }));

  await waitFor(() => expect(onCreated).toHaveBeenCalledWith("r1"));
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe("/api/runs");
  expect(init.method).toBe("POST");
  expect(JSON.parse(init.body)).toEqual({ question: "what is wrong with alert 123?" });
});

test("approve posts the decision with the note", async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: "r1", status: "QUEUED" }), { status: 202 }));
  vi.stubGlobal("fetch", fetchMock);
  const onDecided = vi.fn();
  render(<DecisionForm runId="r1" onDecided={onDecided} />);

  await userEvent.type(screen.getByLabelText(/note/i), "off-peak window");
  await userEvent.click(screen.getByRole("button", { name: /approve/i }));

  await waitFor(() => expect(onDecided).toHaveBeenCalled());
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe("/api/runs/r1/resume");
  expect(init.method).toBe("POST");
  expect(JSON.parse(init.body)).toEqual({ decision: "approve", note: "off-peak window" });
});

test("a 409 shows that the escalation was already decided or expired", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 409, statusText: "Conflict" })));
  const onDecided = vi.fn();
  render(<DecisionForm runId="r1" onDecided={onDecided} />);

  await userEvent.click(screen.getByRole("button", { name: /reject/i }));

  expect(await screen.findByRole("alert")).toHaveTextContent(/already decided or has expired/i);
  expect(onDecided).toHaveBeenCalled(); // the page reloads the run to show what happened
});

test("the pending list shows service, action, reason, summary and time left", async () => {
  const run = {
    id: "r1", question: "q", status: "WAITING_HUMAN", step: "escalate", created_at: "2026-01-01T10:00:00Z", updated_at: "2026-01-01T10:00:00Z",
    escalation: { reason: "restart on critical service checkout-api", action: { action: "restart", service: "checkout-api" }, summary: "Pool exhausted." },
    expires_at: new Date(Date.now() + 90_000).toISOString(),
  };
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify([run]), { status: 200 }));
  vi.stubGlobal("fetch", fetchMock);
  render(<PendingList />);

  expect(await screen.findByText("restart checkout-api")).toBeInTheDocument();
  expect(screen.getByText("restart on critical service checkout-api")).toBeInTheDocument();
  expect(screen.getByText("Pool exhausted.")).toBeInTheDocument();
  expect(screen.getByText(/1m \d\ds left/)).toBeInTheDocument();
  expect(screen.getByRole("link")).toHaveAttribute("href", "#/runs/r1");
  expect(fetchMock.mock.calls[0][0]).toBe("/api/runs?status=WAITING_HUMAN");
});

test("the timeline shows the human decision with its note", () => {
  render(<Timeline events={[{ type: "decision", ts: "2026-01-01T10:00:00Z", status: "approved", note: "off-peak" }]} />);
  expect(screen.getByRole("listitem")).toHaveTextContent("Human decision: approved");
  expect(screen.getByRole("listitem")).toHaveTextContent("off-peak");
});
