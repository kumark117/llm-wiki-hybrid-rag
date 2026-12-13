"use client";
import { useEffect, useState } from "react";
import Shell, { State } from "@/components/Shell";
import { api, ApiFailure } from "@/lib/api";

type Cfg = Record<string, string | number | boolean | null>;

export default function SettingsPage() {
  const [cfg, setCfg] = useState<Cfg | null>(null); const [fp, setFp] = useState(""); const [err, setErr] = useState<string | null>(null); const [edits, setEdits] = useState<Cfg>({}); const [reason, setReason] = useState(""); const [msg, setMsg] = useState("");
  const load = () => api<{ config: Cfg; fingerprint: string }>("/settings").then((r) => { setCfg(r.config); setFp(r.fingerprint); setEdits({}); }).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  const save = async () => { try { const r = await api<{ pending: boolean; message?: string }>("/settings", { method: "PUT", body: { changes: edits, reason } }); setMsg(r.pending ? r.message ?? "Pending" : "Saved as a new configuration version"); load(); } catch (e) { setMsg(e instanceof ApiFailure ? e.body.message : "Failed"); } };
  return (
    <Shell title="Settings">
      <State loading={!cfg && !err} error={err}>
        <div className="glass"><p className="muted">Configuration fingerprint {fp}. Every save is a new version with a reason. Secrets are never shown here.</p>
          <div className="solid"><table><tbody>{cfg && Object.entries(cfg).filter(([, v]) => typeof v !== "object" || v === null).map(([k, v]) => (<tr key={k}><td>{k}</td><td>
            {typeof v === "boolean" ? <input type="checkbox" checked={Boolean(edits[k] ?? v)} onChange={(e) => setEdits({ ...edits, [k]: e.target.checked })} aria-label={k} />
              : <input value={String(edits[k] ?? v ?? "")} onChange={(e) => setEdits({ ...edits, [k]: typeof v === "number" ? Number(e.target.value) : e.target.value })} aria-label={k} />}</td></tr>))}</tbody></table></div>
          <div className="row"><input placeholder="reason for the change" value={reason} onChange={(e) => setReason(e.target.value)} style={{ minWidth: 300 }} aria-label="Reason" />
            <button disabled={Object.keys(edits).length === 0} onClick={save}>Save</button>
            <button className="danger" onClick={async () => confirm("Clear all cached answers?") && setMsg(`Cleared ${(await api<{ cleared: number }>("/cache/clear", { method: "POST" })).cleared} cached answers`)}>Clear cache</button><span role="status">{msg}</span></div></div>
      </State>
    </Shell>
  );
}
