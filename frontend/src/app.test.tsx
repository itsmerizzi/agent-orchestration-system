import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import type { RunEvent } from "./api";
import { NewRunForm } from "./NewRunForm";
import { Timeline } from "./Timeline";

afterEach(() => vi.restoreAllMocks());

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
