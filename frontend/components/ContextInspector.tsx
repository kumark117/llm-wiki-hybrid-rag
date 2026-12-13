"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

interface Cand { chunk_id: string; source_type: "repository" | "wiki"; ref: string; via: string; rerank_score: number | null; tokens: number; decision: string; techniques: string[] }
interface Manifest { budget: { evidence_limit: number; evidence_used: number }; candidates: Cand[]; picked_slugs: string[]; config_fingerprint: string; prompt_version: string; mode: string; reranker_fallback: boolean }

/** Context Inspector (CE-13): budget bar plus an included/dropped table, with source labels and why each was dropped. */
export default function ContextInspector({ runId }: { runId: string }) {
  const [m, setM] = useState<Manifest | null>(null); const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api<Manifest>(`/query/${runId}/context`).then(setM).catch((e) => setErr(e.message)); }, [runId]);
  if (err) return <div className="glass err" role="alert">{err}</div>;
  if (!m) return <div className="glass" role="status">Loading context…</div>;
  const pct = Math.min(100, (m.budget.evidence_used / m.budget.evidence_limit) * 100);
  return (
    <div className="glass">
      <h2>Context Inspector</h2>
      <p className="muted">{m.budget.evidence_used} / {m.budget.evidence_limit} evidence tokens · mode {m.mode} · {m.prompt_version} · config {m.config_fingerprint}{m.reranker_fallback ? " · lexical fallback reranker" : ""}</p>
      <div className="bar" aria-label="Evidence budget used"><i style={{ width: `${pct}%` }} /></div>
      {m.picked_slugs.length > 0 && <p>Contents-list picks: {m.picked_slugs.join(", ")}</p>}
      <div className="solid"><table><thead><tr><th>Source</th><th>Reference</th><th>Via</th><th>Score</th><th>Tokens</th><th>Decision</th></tr></thead>
        <tbody>{m.candidates.map((c) => (<tr key={c.chunk_id}>
          <td><span className={`badge ${c.source_type}`}>{c.source_type === "wiki" ? "◆ Wiki" : "▣ Repository"}</span></td>
          <td>{c.ref}</td><td>{c.via}</td><td>{c.rerank_score?.toFixed(2) ?? "–"}</td><td>{c.tokens}</td>
          <td className={c.decision === "included" ? "okc" : "warn"}>{c.decision}</td></tr>))}</tbody></table></div>
    </div>
  );
}
