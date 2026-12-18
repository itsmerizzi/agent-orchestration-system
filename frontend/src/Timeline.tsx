import type { RunEvent } from "./api";

const time = (ts: string) => new Date(ts).toLocaleTimeString([], { hour12: false });

function Item({ event }: { event: RunEvent }) {
  if (event.type === "status") {
    return <span>Status: <b>{event.status}</b></span>;
  }
  if (event.type === "agent") {
    return <span>Agent started: <b>{event.name}</b></span>;
  }
  if (event.type === "decision") {
    return <span>Human decision: <b>{event.status}</b>{event.note && <> &mdash; &ldquo;{event.note}&rdquo;</>}</span>;
  }
  return (
    <span>
      Tool called: <b>{event.name}</b>
      <code className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-xs">{JSON.stringify(event.args)}</code>
    </span>
  );
}

export function Timeline({ events }: { events: RunEvent[] }) {
  if (events.length === 0) return <p className="text-sm text-slate-500">Waiting for events...</p>;
  return (
    <ol className="space-y-2 border-l-2 border-slate-200 pl-4">
      {events.map((e, i) => (
        <li key={i} className="text-sm">
          <time className="mr-2 font-mono text-xs text-slate-400">{time(e.ts)}</time>
          <Item event={e} />
        </li>
      ))}
    </ol>
  );
}
