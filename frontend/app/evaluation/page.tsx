"use client";
import { useEffect, useState } from "react";
import Shell, { State } from "@/components/Shell";
import { api, ApiFailure } from "@/lib/api";

interface Ver { id: string; number: number; frozen: boolean; used: boolean }
interface Ds { id: string; name: string; versions: Ver[] }
interface Iv { mean_diff: number; ci_low: number; ci_high: number; n: number }
interface Report { verdict: string; reasons: string[]; judgement: Record<string, string>; intervals: Record<string, Iv>; pairs_compared: number; excluded_degraded: string[]; abstentions: Record<string, number>; spec_mean_target_met: boolean; n_with_reference: number; notice: string; wiki_passages_by_origin: Record<string, number> }
interface Estimate { needs_confirmation: boolean; estimate: { usd_total: number; answer_calls: number; judge_calls: number; note: string } }

export default function EvaluationPage() {
  const [ds, setDs] = useState<Ds[]>([]); const [err, setErr] = useState<string | null>(null); const [loading, setLoading] = useState(true);
  const [est, setEst] = useState<{ version: string; e: Estimate } | null>(null); const [pairId, setPairId] = useState(""); const [rep, setRep] = useState<Report | null>(null); const [msg, setMsg] = useState("");
  const load = () => api<Ds[]>("/evaluations/golden-datasets").then(setDs).catch((e) => setErr(e.message)).finally(() => setLoading(false));
  useEffect(() => { load(); }, []);
  const doImport = async (id: string, file: File) => {
    try { const r = await fetch(`/api/v1/evaluations/golden-datasets/${id}/import`, { method: "POST", credentials: "same-origin", headers: { "x-csrf-token": sessionStorage.getItem("csrf") ?? "" }, body: await file.text() });
      setMsg(r.ok ? "Imported as a new version" : `Rejected: ${JSON.stringify((await r.json()).details?.errors?.slice(0, 5))}`); load(); } catch { setMsg("Import failed"); }
  };
  return (
    <Shell title="Evaluation">
      <State loading={loading} error={err} empty={ds.length === 0}>
        {ds.map((d) => (<div className="glass" key={d.id}><h2>{d.name}</h2>
          <input type="file" accept=".jsonl" aria-label={`Import records into ${d.name}`} onChange={(e) => e.target.files?.[0] && doImport(d.id, e.target.files[0])} />
          {d.versions.map((v) => (<div key={v.id} className="row">v{v.number} {v.frozen ? "🔒 frozen" : "draft"}{v.used ? " · used" : ""}
            <button onClick={async () => setEst({ version: v.id, e: await api<Estimate>("/evaluations/comparisons", { method: "POST", body: { dataset_version_id: v.id } }) })}>Compare vector-only vs hybrid…</button></div>))}</div>))}
      </State>
      {est && (<div className="glass raised" role="dialog" aria-label="Confirm cost"><h2>Estimated cost</h2>
        <p>{est.e.estimate.answer_calls} answers + {est.e.estimate.judge_calls} judge calls ≈ <strong>US${est.e.estimate.usd_total}</strong></p><p className="muted">{est.e.estimate.note}</p>
        <div className="row"><button onClick={async () => { try { await api("/evaluations/comparisons", { method: "POST", body: { dataset_version_id: est.version, confirm: true } }); setMsg("Queued: see Jobs"); setEst(null); } catch (e) { setMsg(e instanceof ApiFailure ? e.body.message : "Failed"); } }}>Start (spends money)</button><button onClick={() => setEst(null)}>Cancel</button></div></div>)}
      <div className="glass"><h2>Report</h2><div className="row"><input placeholder="comparison (pair) id" value={pairId} onChange={(e) => setPairId(e.target.value)} aria-label="Pair id" />
        <button onClick={() => api<Report>(`/evaluations/comparisons/${pairId}`).then(setRep).catch((e) => setMsg(String(e.message)))}>Load</button></div>
        {rep && (<><p>Verdict: <strong className={rep.verdict === "pass" ? "okc" : rep.verdict === "fail" ? "err" : "warn"}>{rep.verdict}</strong> ({rep.pairs_compared} pairs; {rep.n_with_reference} with references)</p>
          {rep.reasons.map((r) => <p key={r} className="warn">{r}</p>)}
          <div className="solid"><table><thead><tr><th>Metric</th><th>Mean diff (hybrid − vector)</th><th>95% interval</th><th>n</th></tr></thead><tbody>
            {Object.entries(rep.intervals).map(([m, iv]) => (<tr key={m}><td>{m}</td><td>{iv.mean_diff.toFixed(3)}</td><td>[{iv.ci_low.toFixed(3)}, {iv.ci_high.toFixed(3)}]</td><td>{iv.n}</td></tr>))}</tbody></table></div>
          <p className="muted">Judgement: {JSON.stringify(rep.judgement)} · spec mean target {rep.spec_mean_target_met ? "met" : "not met"} · abstentions {JSON.stringify(rep.abstentions)} · Wiki passages by origin {JSON.stringify(rep.wiki_passages_by_origin)}</p>
          <p className="muted">{rep.notice}</p></>)}
        <span role="status">{msg}</span></div>
    </Shell>
  );
}
