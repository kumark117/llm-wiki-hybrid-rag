"use client";
import { useEffect, useState } from "react";
import Shell, { State } from "@/components/Shell";
import { api } from "@/lib/api";

interface Row { id: number; ts: string; operation: string; process: string; status: string; message: string; job_id: string | null; run_id: string | null }

export default function WikiActivity() {
  const [rows, setRows] = useState<Row[]>([]); const [op, setOp] = useState(""); const [job, setJob] = useState(""); const [err, setErr] = useState<string | null>(null); const [loading, setLoading] = useState(true);
  useEffect(() => { setLoading(true); const p = new URLSearchParams(); if (op) p.set("operation", op); if (job) p.set("job_id", job);
    api<Row[]>(`/wiki/audit?${p}`).then(setRows).catch((e) => setErr(e.message)).finally(() => setLoading(false)); }, [op, job]);
  return (
    <Shell title="Wiki Activity">
      <div className="row"><input placeholder="operation" value={op} onChange={(e) => setOp(e.target.value)} aria-label="Operation filter" />
        <input placeholder="job id" value={job} onChange={(e) => setJob(e.target.value)} aria-label="Job filter" /></div>
      <State loading={loading} error={err} empty={rows.length === 0}>
        <div className="solid"><table><thead><tr><th>#</th><th>Time</th><th>Process</th><th>Operation</th><th>Status</th><th>Message</th></tr></thead>
          <tbody>{rows.map((r) => (<tr key={r.id}><td>{r.id}</td><td>{r.ts.slice(11, 23)}</td><td>{r.process}</td><td>{r.operation}</td><td className={r.status === "failed" ? "err" : ""}>{r.status}</td><td>{r.message}</td></tr>))}</tbody></table></div>
      </State>
    </Shell>
  );
}
