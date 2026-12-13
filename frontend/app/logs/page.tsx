"use client";
import { useEffect, useRef, useState } from "react";
import ContextInspector from "@/components/ContextInspector";
import Shell, { State } from "@/components/Shell";
import { api } from "@/lib/api";

interface Log { id: number; ts: string; severity: string; component: string; message: string; request_id: string | null; run_id: string | null; job_id: string | null; trace_id: string | null }
interface Node { id: string; name: string; status: string; duration_ms: number; depth: number; attributes: Record<string, unknown>; children: Node[] }
interface Trace { trace_id: string; total_ms: number; tree: Node[] }
interface Metrics { latency_ms: Record<string, { count: number; p50: number | null; p95: number | null }>; tokens: Record<string, number>; cost_usd: number; cache: { hit_rate: number | null }; jobs: Record<string, number>; queries: Record<string, number> }

const flat = (ns: Node[]): Node[] => ns.flatMap((n) => [n, ...flat(n.children)]);

export default function LogsPage() {
  const [logs, setLogs] = useState<Log[]>([]); const [err, setErr] = useState<string | null>(null); const [loading, setLoading] = useState(true);
  const [f, setF] = useState({ severity: "", component: "", id: "", q: "" }); const [trace, setTrace] = useState<Trace | null>(null); const [span, setSpan] = useState<Node | null>(null);
  const [m, setM] = useState<Metrics | null>(null); const [live, setLive] = useState<Log[]>([]); const [paused, setPaused] = useState(false); const [runId, setRunId] = useState<string | null>(null);
  const pausedRef = useRef(false); pausedRef.current = paused;
  const load = () => { const p = new URLSearchParams(); if (f.severity) p.set("severity", f.severity); if (f.component) p.set("component", f.component); if (f.q) p.set("q", f.q);
    if (f.id) { p.set(f.id.length === 32 && !f.id.startsWith("run") ? "request_id" : "run_id", f.id); }
    setLoading(true); api<Log[]>(`/observability/logs?${p}`).then(setLogs).catch((e) => setErr(e.message)).finally(() => setLoading(false)); };
  useEffect(() => { load(); api<Metrics>("/observability/metrics").then(setM).catch(() => undefined);
    const run = new URLSearchParams(window.location.search).get("run"); if (run) setF((o) => ({ ...o, id: run }));
    const es = new EventSource("/api/v1/observability/events"); es.addEventListener("log", (e) => { if (!pausedRef.current) setLive((l) => [JSON.parse((e as MessageEvent).data) as Log, ...l].slice(0, 80)); });
    return () => es.close(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const open = async (l: Log) => { if (l.trace_id) { setTrace(await api<Trace>(`/observability/traces/${l.trace_id}`)); setSpan(null); } setRunId(l.run_id); };
  return (
    <Shell title="Logs & Traces">
      {m && (<div className="row">
        <div className="glass"><h2>Latency (query)</h2>p50 {m.latency_ms["rag.query"]?.p50?.toFixed(0) ?? "–"} ms · p95 {m.latency_ms["rag.query"]?.p95?.toFixed(0) ?? "–"} ms</div>
        <div className="glass"><h2>Tokens / cost</h2>{m.tokens.input} in · {m.tokens.output} out · US${m.cost_usd}</div>
        <div className="glass"><h2>Cache hit</h2>{m.cache.hit_rate === null ? "–" : `${(m.cache.hit_rate * 100).toFixed(0)}%`}</div>
        <div className="glass"><h2>Jobs</h2>{Object.entries(m.jobs).map(([k, v]) => `${k}: ${v}`).join(" · ") || "none"}</div></div>)}
      <div className="glass"><div className="row">
        <select value={f.severity} onChange={(e) => setF({ ...f, severity: e.target.value })} aria-label="Severity"><option value="">any severity</option>{["DEBUG", "INFO", "WARNING", "ERROR"].map((s) => <option key={s}>{s}</option>)}</select>
        <input placeholder="component (e.g. app.jobs)" value={f.component} onChange={(e) => setF({ ...f, component: e.target.value })} aria-label="Component" />
        <input placeholder="request / run id" value={f.id} onChange={(e) => setF({ ...f, id: e.target.value })} aria-label="Id" />
        <input placeholder="text" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} aria-label="Text" /><button onClick={load}>Apply</button></div></div>
      <State loading={loading} error={err} empty={logs.length === 0}>
        <div className="solid" style={{ maxHeight: 280 }}><table><thead><tr><th>Time</th><th>Sev</th><th>Component</th><th>Message</th><th>IDs</th></tr></thead><tbody>
          {logs.map((l) => (<tr key={l.id} onClick={() => open(l)} style={{ cursor: "pointer" }}><td>{l.ts.slice(11, 23)}</td><td className={l.severity === "ERROR" ? "err" : ""}>{l.severity}</td><td>{l.component}</td><td>{l.message}</td>
            <td className="muted">{[l.request_id && `req ${l.request_id.slice(0, 6)}`, l.run_id && `run ${l.run_id.slice(0, 6)}`, l.job_id && `job ${l.job_id.slice(0, 6)}`].filter(Boolean).join(" ")}</td></tr>))}</tbody></table></div>
      </State>
      {trace && (<div className="glass"><h2>Trace waterfall ({trace.total_ms.toFixed(0)} ms)</h2><div className="solid">
        {flat(trace.tree).map((n) => (<div key={n.id} onClick={() => setSpan(n)} style={{ marginLeft: n.depth * 16, cursor: "pointer" }}>{n.name} <span className="muted">{n.duration_ms.toFixed(0)} ms</span>
          <div className="bar" style={{ width: `${Math.max(2, (n.duration_ms / Math.max(1, trace.total_ms)) * 100)}%` }}><i /></div></div>))}</div>
        {span && <div className="solid"><strong>{span.name}</strong> · {span.status}<pre>{JSON.stringify(span.attributes, null, 1)}</pre></div>}</div>)}
      {runId && <ContextInspector runId={runId} />}
      <div className="glass"><h2>Live tail</h2><button onClick={() => setPaused(!paused)}>{paused ? "Resume" : "Pause"}</button>
        <div className="solid" style={{ maxHeight: 200 }}>{live.map((l, i) => <div key={i}><span className="muted">{l.ts?.slice(11, 23)}</span> {l.severity} {l.message}</div>)}</div></div>
    </Shell>
  );
}
