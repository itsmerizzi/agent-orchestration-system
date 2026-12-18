import type { Status } from "./api";

const COLORS: Record<Status, string> = {
  QUEUED: "bg-slate-200 text-slate-700",
  RUNNING: "bg-blue-100 text-blue-800",
  WAITING_HUMAN: "bg-amber-100 text-amber-800",
  DONE: "bg-green-100 text-green-800",
  FAILED: "bg-red-100 text-red-800",
  EXPIRED: "bg-orange-100 text-orange-800",
};

export const StatusBadge = ({ status }: { status: Status }) => (
  <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${COLORS[status]}`}>{status}</span>
);
