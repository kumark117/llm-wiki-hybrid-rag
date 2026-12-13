"use client";
import { useEffect, useState } from "react";
import Shell, { State } from "@/components/Shell";
import { api, ApiFailure } from "@/lib/api";

interface Conv { id: string; title: string; updated_at: string }
interface Turn { run_id: string; question: string; answer: string; status: string; cache_status: string }
interface Thread { title: string; summary: string; turns: Turn[] }
interface Evalu { status: string; metrics: Record<string, { score: number | null; applicable: boolean }>; judge_commentary: string; limitations: string[] }

export default function HistoryPage() {
  const [convs, setConvs] = useState<Conv[]>([]); const [err, setErr] = useState<string | null>(null); const [loading, setLoading] = useState(true);
  const [thread, setThread] = useState<Thread | null>(null); const [ev, setEv] = useState<Record<string, Evalu>>({}); const [msg, setMsg] = useState("");
  useEffect(() => { api<Conv[]>("/conversations").then(setConvs).catch((e) => setErr(e.message)).finally(() => setLoading(false)); }, []);
  const evaluate = async (runId: string) => {
    try {
      const r = await api<{ evaluation_id: string }>(`/query/${runId}/evaluate`, { method: "POST" }); setMsg("Evaluating…");
      for (let i = 0; i < 20; i++) { const e = await api<Evalu>(`/evaluations/${r.evaluation_id}`); if (e.status === "done") { setEv((o) => ({ ...o, [runId]: e })); setMsg(""); return; } await new Promise((s) => setTimeout(s, 1500)); }
      setMsg("Still running: check again later");
    } catch (e) { setMsg(e instanceof ApiFailure ? e.body.message : "Failed"); }
  };
  return (
    <Shell title="History">
      <State loading={loading} error={err} empty={convs.length === 0}>
        <div className="row" style={{ alignItems: "flex-start" }}>
          <div className="glass" style={{ minWidth: 260 }}>{convs.map((c) => (<div key={c.id}><button onClick={async () => setThread(await api<Thread>(`/conversations/${c.id}`))}>{c.title}</button></div>))}</div>
          {thread && (<div className="glass" style={{ flex: 1 }}><h2>{thread.title}</h2>{thread.summary && <p className="muted">Summary of earlier turns: {thread.summary}</p>}
            {thread.turns.map((t) => (<div key={t.run_id}><p><strong>Q:</strong> {t.question}</p><pre>{t.answer}</pre>
              <div className="row"><span className="muted">{t.status} · cache {t.cache_status}</span><button onClick={() => evaluate(t.run_id)}>Evaluate</button>
                <button onClick={() => api(`/query/${t.run_id}/save-to-wiki`, { method: "POST" }).then(() => setMsg("Saved as a draft page (needs admin approval)")).catch((e) => setMsg(String(e.message)))}>Save to Wiki</button>
                <a href={`/logs?run=${t.run_id}`}>Trace</a></div>
              {ev[t.run_id] && (<div className="solid"><table><tbody>{Object.entries(ev[t.run_id]!.metrics).map(([k, v]) => (<tr key={k}><td>{k}</td><td>{v.applicable ? v.score?.toFixed(2) : "not applicable"}</td></tr>))}</tbody></table>
                <p>Judge commentary: {ev[t.run_id]!.judge_commentary}</p><ul>{ev[t.run_id]!.limitations.map((l) => <li key={l} className="muted">{l}</li>)}</ul></div>)}</div>))}
            <span role="status">{msg}</span></div>)}
        </div>
      </State>
    </Shell>
  );
}
