"use client";
import { useCallback, useEffect, useState } from "react";
import Shell, { State } from "@/components/Shell";
import { api, ApiFailure } from "@/lib/api";

interface Repo { id: string; name: string; root_path: string; active_index: { number: number; namespace: string; counts: Record<string, unknown> } | null }

export default function RepositoryPage() {
  const [repos, setRepos] = useState<Repo[]>([]); const [err, setErr] = useState<string | null>(null); const [loading, setLoading] = useState(true);
  const [name, setName] = useState(""); const [path, setPath] = useState(""); const [msg, setMsg] = useState(""); const [plan, setPlan] = useState<unknown>(null);
  const load = useCallback(() => api<Repo[]>("/repositories").then(setRepos).catch((e) => setErr(e.message)).finally(() => setLoading(false)), []);
  useEffect(() => { load(); }, [load]);
  const run = async (fn: () => Promise<unknown>, ok: string) => { try { await fn(); setMsg(ok); load(); } catch (e) { setMsg(e instanceof ApiFailure ? e.body.message : "Failed"); } };
  return (
    <Shell title="Repository & Indexing">
      <div className="glass"><h2>Add repository</h2><div className="row">
        <input placeholder="name" value={name} onChange={(e) => setName(e.target.value)} aria-label="Name" />
        <input placeholder="absolute path (inside REPOSITORY_ROOT)" value={path} onChange={(e) => setPath(e.target.value)} style={{ minWidth: 320 }} aria-label="Path" />
        <button onClick={() => run(() => api("/repositories", { method: "POST", body: { name, root_path: path } }), "Added")}>Add</button><span role="status">{msg}</span></div></div>
      <State loading={loading} error={err} empty={repos.length === 0}>
        {repos.map((r) => (<div className="glass" key={r.id}><h2>{r.name} <span className="muted">{r.root_path}</span></h2>
          <p>{r.active_index ? `Active index v${r.active_index.number} (${r.active_index.namespace})` : "Not indexed yet"}</p>
          <div className="row"><button onClick={() => run(() => api("/ingestion/preview", { method: "POST", body: { repository_id: r.id } }), "Dry run queued: see Jobs")}>Dry run</button>
            <button onClick={() => run(() => api("/ingestion/jobs", { method: "POST", body: { repository_id: r.id }, idempotencyKey: crypto.randomUUID() }), "Ingestion queued: see Jobs (embeds with your provider)")}>Start ingestion</button></div></div>))}
      </State>
      <div className="glass"><h2>Stale index cleanup</h2><button onClick={async () => setPlan(await api("/index/cleanup", { method: "POST", body: { dry_run: true } }))}>Preview cleanup</button>
        {plan !== null && <div className="solid"><pre>{JSON.stringify(plan, null, 1)}</pre></div>}</div>
    </Shell>
  );
}
