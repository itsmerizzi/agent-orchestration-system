import { useEffect, useState } from "react";

/** Counts down to the deadline of an escalation. */
export function TimeLeft({ until }: { until: string }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const s = Math.max(0, Math.round((Date.parse(until) - now) / 1000));
  if (s === 0) return <span>expired</span>;
  return <span>{Math.floor(s / 60)}m {String(s % 60).padStart(2, "0")}s left</span>;
}
