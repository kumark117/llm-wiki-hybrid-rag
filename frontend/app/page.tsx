"use client";
import { useEffect, useState } from "react";
import Shell, { State } from "@/components/Shell";
import { api } from "@/lib/api";

interface Dash { index: Record<string, unknown> | null; wiki: Record<string, number>; jobs: Record<string, number>; queries: number; cache: Record<string, number> }

export default function Dashboard() {
  const [d, setD] = useState<Dash | null>(null); const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api<Dash>("/dashboard").then(setD).catch((e) => setErr(String(e.message ?? e))); }, []);
  return (
    <Shell title="Dashboard">
      <State loading={!d && !err} error={err}>
        {d && (<div className="row">
          <div className="glass"><h2>Index</h2><pre>{JSON.stringify(d.index, null, 1)}</pre></div>
          <div className="glass"><h2>Wiki</h2><pre>{JSON.stringify(d.wiki, null, 1)}</pre></div>
          <div className="glass"><h2>Jobs</h2><pre>{JSON.stringify(d.jobs, null, 1)}</pre></div>
          <div className="glass"><h2>Queries</h2><p>{d.queries}</p></div>
        </div>)}
      </State>
    </Shell>
  );
}
