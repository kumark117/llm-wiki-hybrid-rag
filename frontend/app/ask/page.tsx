"use client";
import { useState } from "react";
import ContextInspector from "@/components/ContextInspector";
import Shell from "@/components/Shell";
import { ApiFailure, streamPost } from "@/lib/api";

interface Citation { n: number; ref: string; title: string; source_type: "repository" | "wiki"; cited_text: string; chunk_id: string }
interface Result { run_id: string; answer: string; status: string; citations: Citation[]; warnings: string[]; retrieval: { repository: { status: string; hits: number }; wiki: { status: string; hits: number; picked: string[] }; included: number }; nearest_sources: { ref: string }[] }

/** Strip anything that is not plain text: answers are model output, so no HTML, remote images or scripts are ever rendered (§6.6). */
function plain(text: string): string { return text.replace(/!\[[^\]]*\]\([^)]*\)/g, "[image removed]"); }

export default function Ask() {
  const [q, setQ] = useState(""); const [mode, setMode] = useState("hybrid"); const [busy, setBusy] = useState(false);
  const [stages, setStages] = useState<string[]>([]); const [text, setText] = useState(""); const [res, setRes] = useState<Result | null>(null);
  const [err, setErr] = useState<string | null>(null); const [runId, setRunId] = useState<string | null>(null); const [inspect, setInspect] = useState(false);
  async function submit() {
    setBusy(true); setErr(null); setRes(null); setText(""); setStages([]); setRunId(null); setInspect(false);
    try {
      await streamPost("/query", { question: q, retrieval_mode: mode }, (ev, data) => {
        const d = data as Record<string, unknown>;
        if (ev === "run") setRunId(String(d.run_id));
        else if (ev === "stage" && d.status === "done") setStages((s) => [...s, String(d.stage)]);
        else if (ev === "token") setText((t) => t + String(d.text));
        else if (ev === "result") setRes(d as unknown as Result);
        else if (ev === "error") setErr(String(d.message));
      });
    } catch (e) { setErr(e instanceof ApiFailure ? e.body.message : "Request failed"); } finally { setBusy(false); }
  }
  return (
    <Shell title="Ask">
      <div className="glass">
        <textarea value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about the repository…" aria-label="Question" />
        <div className="row">
          <select value={mode} onChange={(e) => setMode(e.target.value)} aria-label="Retrieval mode"><option value="hybrid">Hybrid (repository + Wiki)</option><option value="vector_only">Repository only</option></select>
          <button disabled={busy || !q.trim()} onClick={submit}>{busy ? "Working…" : "Ask"}</button>
          <span className="muted" role="status">{stages.join(" → ")}</span>
        </div>
      </div>
      {err && <div className="glass err" role="alert">{err}</div>}
      {(text || res) && (
        <div className="glass">
          <h2>Answer {res?.status === "partial" && <span className="warn">(partial)</span>}{res?.status === "abstained" && <span className="warn">(no answer found)</span>}</h2>
          <pre>{plain(res?.answer ?? text)}</pre>
          {res?.warnings.map((w) => <p key={w} className="warn">⚠ {w}</p>)}
          {res && res.citations.length > 0 && (<><h2>Sources</h2><ol>{res.citations.map((c) => (
            <li key={c.chunk_id}><span className={`badge ${c.source_type}`}>{c.source_type === "wiki" ? "◆ Wiki" : "▣ Repository"}</span> {c.title} <span className="muted">{c.ref}</span></li>))}</ol></>)}
          {res && <p className="muted">Repository: {res.retrieval.repository.hits} hits ({res.retrieval.repository.status}) · Wiki: {res.retrieval.wiki.hits} hits ({res.retrieval.wiki.status}) · {res.retrieval.included} passages in context</p>}
          {res && res.nearest_sources.length > 0 && <p className="muted">Nearest sources: {res.nearest_sources.map((n) => n.ref).join(", ")}</p>}
          {runId && <div className="row"><button onClick={() => setInspect(!inspect)}>{inspect ? "Hide" : "Show"} context</button><a href={`/logs?run=${runId}`}>Logs &amp; traces</a></div>}
        </div>)}
      {inspect && runId && <ContextInspector runId={runId} />}
    </Shell>
  );
}
