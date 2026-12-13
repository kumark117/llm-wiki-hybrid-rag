"use client";
import { useCallback, useEffect, useState } from "react";
import Shell, { State } from "@/components/Shell";
import { api } from "@/lib/api";

interface Job { id: string; kind: string; status: string; progress: number; attempts: number; error: string; result: Record<string, unknown> }

export default function JobsPage() {
  const [jobs, setJobs] = useState<Job[]>([]); const [err, setErr] = useState<string | null>(null); const [loading, setLoading] = useState(true); const [status, setStatus] = useState("");
  const load = useCallback(() => api<Job[]>(`/jobs${status ? `?status=${status}` : ""}`).then(setJobs).catch((e) => setErr(e.message)).finally(() => setLoading(false)), [status]);
  useEffect(() => { load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [load]);
  return (
    <Shell title="Jobs">
      <div className="row"><select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status filter"><option value="">all</option>
        {["queued", "running", "succeeded", "partially_succeeded", "failed", "cancelled"].map((s) => <option key={s}>{s}</option>)}</select></div>
      <State loading={loading} error={err} empty={jobs.length === 0}>
        <div className="solid"><table><thead><tr><th>Kind</th><th>Status</th><th>Progress</th><th>Tries</th><th>Detail</th><th /></tr></thead><tbody>
          {jobs.map((j) => (<tr key={j.id}><td>{j.kind}</td><td className={j.status === "failed" ? "err" : ""}>{j.status}</td>
            <td><div className="bar"><i style={{ width: `${j.progress * 100}%` }} /></div></td><td>{j.attempts}</td><td>{j.error || JSON.stringify(j.result).slice(0, 120)}</td>
            <td>{["queued", "running"].includes(j.status) && <button onClick={() => api(`/jobs/${j.id}/cancel`, { method: "POST" }).then(load)}>Cancel</button>}
              {["failed", "cancelled"].includes(j.status) && <button onClick={() => api(`/jobs/${j.id}/retry`, { method: "POST" }).then(load)}>Retry</button>}</td></tr>))}</tbody></table></div>
      </State>
    </Shell>
  );
}
