"use client";
import { useState } from "react";
import Shell from "@/components/Shell";
import { api, ApiFailure } from "@/lib/api";

interface Draft { version_id: string; slug: string; state: string; content: string; sources: string[]; verification: { ok: boolean; problems: string[] } }
interface Build { id: string; status: string; kind: string; plan: { slug: string; title: string; type: string }[]; estimate: { usd: number; pages: number; note: string }; drafts: Draft[] }
interface Finding { kind: string; basis: string; message: string }

export default function WikiBuildPage() {
  const [repo, setRepo] = useState(""); const [build, setBuild] = useState<Build | null>(null); const [msg, setMsg] = useState(""); const [findings, setFindings] = useState<Finding[]>([]);
  const run = async (fn: () => Promise<void>) => { try { await fn(); } catch (e) { setMsg(e instanceof ApiFailure ? e.body.message : "Failed"); } };
  const reload = async (id: string) => setBuild(await api<Build>(`/wiki/build/${id}`));
  return (
    <Shell title="Wiki builder & review">
      <div className="glass"><h2>1 · Plan</h2><div className="row"><input placeholder="repository id" value={repo} onChange={(e) => setRepo(e.target.value)} aria-label="Repository id" />
        <button onClick={() => run(async () => setBuild(await api<Build>("/wiki/build", { method: "POST", body: { repository_id: repo } })))}>Plan pages</button></div></div>
      {build && (<div className="glass"><h2>2 · Check the plan ({build.kind}, {build.status})</h2><p>{build.plan.length} pages. Estimated cost <strong>US${build.estimate.usd}</strong> <span className="muted">({build.estimate.note})</span></p>
        <ul>{build.plan.map((p) => <li key={p.slug}>{p.title} <span className="muted">{p.slug} · {p.type}</span></li>)}</ul>
        {build.status === "planned" && <button onClick={() => run(async () => { await api(`/wiki/build/${build.id}/approve-plan`, { method: "POST" }); setMsg("Writing started: see Jobs, then reload"); })}>Approve plan (spends money)</button>}
        <button onClick={() => reload(build.id)}>Reload</button></div>)}
      {build && build.drafts.length > 0 && (<div className="glass"><h2>3 · Review drafts</h2>
        <button onClick={() => run(async () => { await api("/wiki/drafts/approve", { method: "POST", body: { build_id: build.id } }); setMsg("All drafts approved: indexing queued"); })}>Approve all</button>
        {build.drafts.map((d) => (<div key={d.version_id} className="row" style={{ alignItems: "flex-start" }}>
          <div className="solid" style={{ flex: 2 }}><strong>{d.slug}</strong> <span className={d.verification.ok ? "okc" : "err"}>{d.verification.ok ? "verified" : d.verification.problems.join("; ")}</span><pre>{d.content}</pre></div>
          <div className="solid" style={{ flex: 1 }}><strong>Sources</strong><ul>{d.sources.map((s) => <li key={s}>{s}</li>)}</ul></div>
          <div><button onClick={() => run(async () => { await api("/wiki/drafts/approve", { method: "POST", body: { version_ids: [d.version_id] } }); setMsg(`Approved ${d.slug}`); })}>Approve</button>
            <button className="danger" onClick={() => run(async () => { await api("/wiki/drafts/reject", { method: "POST", body: { version_ids: [d.version_id] } }); setMsg(`Rejected ${d.slug}`); })}>Reject</button></div></div>))}</div>)}
      <div className="glass"><h2>Lint</h2><div className="row">
        {(["rule", "model"] as const).map((k) => <button key={k} onClick={() => run(async () => { const r = await api<{ job_id: string }>("/wiki/lint", { method: "POST", body: { kind: k } }); setMsg(`Lint (${k}) queued`); setTimeout(async () => setFindings(await api<Finding[]>(`/wiki/lint/${r.job_id}`)), 3000); })}>Run {k} lint{k === "model" ? " (spends money, capped)" : ""}</button>)}</div>
        {findings.length > 0 && <div className="solid"><table><tbody>{findings.map((f, i) => <tr key={i}><td>{f.kind}</td><td className="muted">{f.basis}</td><td>{f.message}</td></tr>)}</tbody></table></div>}
        <span role="status">{msg}</span></div>
    </Shell>
  );
}
