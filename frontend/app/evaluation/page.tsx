"use client";
import { useEffect, useState } from "react";
import Shell, { State } from "@/components/Shell";
import { api, ApiFailure } from "@/lib/api";

interface Ver { id: string; number: number; frozen: boolean; used: boolean }
interface Ds { id: string; name: string; versions: Ver[] }
interface Iv { mean_diff: number; ci_low: number; ci_high: number; n: number }
interface Mean { mean: number | null; n: number }
interface PairRow { id: string; mode: string; status: string; created_at: string; label?: string }
interface Report { means: Record<string, Record<string, Mean | number>>; verdict: string; reasons: string[]; judgement: Record<string, string>; intervals: Record<string, Iv>; pairs_compared: number; excluded_degraded: string[]; abstentions: Record<string, number>; spec_mean_target_met: boolean; n_with_reference: number; notice: string; wiki_passages_by_origin: Record<string, number> }
interface Estimate { needs_confirmation: boolean; estimate: { usd_total: number; answer_calls: number; judge_calls: number; note: string } }

const LEAN = { eval_metrics: ["faithfulness", "context_recall", "answer_correctness"] };
const LABEL: Record<string, string> = { faithfulness: "Faithfulness (answer backed by retrieved text)", context_recall: "Context recall (retrieved text holds the reference facts)", answer_correctness: "Answer correctness", recall_at_k: "Source recall@k (right files retrieved)", mrr: "Mean reciprocal rank", answer_relevancy: "Answer relevancy", context_precision: "Context precision" };
const WHY: Record<string, string> = { pass: "meets the pre-set rule", fail: "does not meet the rule", inconclusive: "not enough evidence" };

export default function EvaluationPage() {
  const [ds, setDs] = useState<Ds[]>([]); const [err, setErr] = useState<string | null>(null); const [loading, setLoading] = useState(true);
  const [est, setEst] = useState<{ version: string; e: Estimate } | null>(null); const [pairId, setPairId] = useState(""); const [rep, setRep] = useState<Report | null>(null); const [msg, setMsg] = useState(""); const [pairs, setPairs] = useState<PairRow[]>([]); const [lean, setLean] = useState(true);
  const load = () => api<Ds[]>("/evaluations/golden-datasets").then(setDs).catch((e) => setErr(e.message)).finally(() => setLoading(false));
  const loadPairs = async () => {
    try {
      const rows = (await api<PairRow[]>("/evaluations/runs?limit=100")).filter((x) => x.mode === "pair" && x.status === "done");
      const labelled = await Promise.all(rows.map(async (x) => {
        try { const r = await api<Report>(`/evaluations/comparisons/${x.id}`); return { ...x, label: `${r.pairs_compared} questions · ${r.verdict}${r.abstentions.hybrid ? ` · ${r.abstentions.hybrid} refusals` : ""}` }; } catch { return x; }
      }));
      setPairs(labelled);
    } catch { /* the list is a convenience; the id box still works */ }
  };
  useEffect(() => { load(); loadPairs(); }, []);
  const open = (id: string) => { setPairId(id); api<Report>(`/evaluations/comparisons/${id}`).then(setRep).catch((e) => setMsg(String(e.message))); };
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
            <button onClick={async () => setEst({ version: v.id, e: await api<Estimate>("/evaluations/comparisons", { method: "POST", body: { dataset_version_id: v.id, cfg_overrides: lean ? LEAN : {} } }) })}>Compare vector-only vs hybrid…</button></div>))}</div>))}
      </State>
      {est && (<div className="glass raised" role="dialog" aria-label="Confirm cost"><h2>Estimated cost</h2>
        <label><input type="checkbox" checked={lean} onChange={(e) => setLean(e.target.checked)} /> Lean: judge only faithfulness, context recall and answer correctness (about half the cost). Close and reopen this box after changing it to refresh the estimate.</label>
        <p>{est.e.estimate.answer_calls} answers + {est.e.estimate.judge_calls} judge calls ≈ <strong>US${est.e.estimate.usd_total}</strong></p><p className="muted">{est.e.estimate.note}</p>
        <div className="row"><button onClick={async () => { try { await api("/evaluations/comparisons", { method: "POST", body: { dataset_version_id: est.version, confirm: true, cfg_overrides: lean ? LEAN : {} } }); setMsg("Queued: see Jobs"); setEst(null); loadPairs(); } catch (e) { setMsg(e instanceof ApiFailure ? e.body.message : "Failed"); } }}>Start (spends money)</button><button onClick={() => setEst(null)}>Cancel</button></div></div>)}
      <div className="glass"><h2>Report</h2>
        {pairs.length > 0 && (<div className="row" aria-label="Finished comparisons">{pairs.map((x) => (<button key={x.id} onClick={() => open(x.id)}>{new Date(x.created_at).toLocaleString()} · {x.label ?? x.id.slice(0, 6)}</button>))}</div>)}
        <div className="row"><input placeholder="comparison (pair) id" value={pairId} onChange={(e) => setPairId(e.target.value)} aria-label="Pair id" />
          <button onClick={() => open(pairId)}>Load</button></div>
        {rep && (<><p>Verdict: <strong className={rep.verdict === "pass" ? "okc" : rep.verdict === "fail" ? "err" : "warn"}>{rep.verdict}</strong> ({rep.pairs_compared} questions compared in both modes; {rep.n_with_reference} with reference answers)</p>
          {rep.reasons.map((r) => <p key={r} className="warn">{r}</p>)}
          <div className="solid"><table><thead><tr><th>Measure</th><th>Repository only</th><th>With Wiki (hybrid)</th><th>Gain</th><th>95% interval of the gain</th></tr></thead><tbody>
            {Object.keys(rep.means.hybrid ?? {}).filter((m) => typeof rep.means.hybrid?.[m] === "object").map((m) => {
              const a = (rep.means.vector_only?.[m] as Mean).mean, b = (rep.means.hybrid?.[m] as Mean).mean, iv = rep.intervals[m];
              return (<tr key={m}><td>{LABEL[m] ?? m}</td><td>{a === null ? "–" : a.toFixed(2)}</td><td>{b === null ? "–" : b.toFixed(2)}</td>
                <td>{a === null || b === null ? "–" : (b - a >= 0 ? "+" : "") + (b - a).toFixed(2)}</td><td>{iv ? `[${iv.ci_low.toFixed(2)}, ${iv.ci_high.toFixed(2)}]` : "(not part of the verdict)"}</td></tr>);
            })}</tbody></table></div>
          <p>{Object.entries(rep.judgement).map(([m, j]) => `${LABEL[m] ?? m}: ${j} (${WHY[j] ?? j})`).join(" · ")}</p>
          <p className="muted">Refusals to answer: repository only {rep.abstentions.vector_only ?? 0}, hybrid {rep.abstentions.hybrid ?? 0} · questions excluded after provider failures: {rep.excluded_degraded.length} · passages used by hybrid, by origin: {Object.entries(rep.wiki_passages_by_origin).map(([k, v]) => `${k} ${v}`).join(", ")}</p>
          <p className="muted">{rep.notice}</p></>)}
        <span role="status">{msg}</span></div>
    </Shell>
  );
}
