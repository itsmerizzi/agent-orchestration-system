import { useEffect, useState } from "react";
import { NewRunForm } from "./NewRunForm";
import { PendingList } from "./PendingList";
import { RunDetail } from "./RunDetail";
import { RunList } from "./RunList";

// Two screens, so a hash is enough instead of a router: #/ (new run + list) and #/runs/<id>
const useHash = () => {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const onChange = () => setHash(location.hash);
    addEventListener("hashchange", onChange);
    return () => removeEventListener("hashchange", onChange);
  }, []);
  return hash;
};

export default function App() {
  const runId = useHash().match(/^#\/runs\/(.+)$/)?.[1];
  return (
    <main className="mx-auto max-w-3xl space-y-6 p-6">
      <h1 className="text-2xl font-bold"><a href="#/">Incident triage</a></h1>
      {runId ? (
        <RunDetail id={runId} />
      ) : (
        <>
          <NewRunForm onCreated={(id) => (location.hash = `#/runs/${id}`)} />
          <PendingList />
          <RunList />
        </>
      )}
    </main>
  );
}
