"use client";
import { useCallback, useEffect, useState } from "react";
import Shell, { State } from "@/components/Shell";
import { api, ApiFailure } from "@/lib/api";

interface Doc { id: string; slug: string; title: string; type: string; origin: string; summary: string; status: string; live: boolean; stale: boolean }
interface Page { rendered: string | null; live_version: { number: number; content: string } | null; latest_version?: { number: number; content: string } }
interface Links { links: { slug: string; resolved: boolean }[]; backlinks: { slug: string; title: string }[] }

export default function WikiPage() {
  const [docs, setDocs] = useState<Doc[]>([]); const [sel, setSel] = useState<Doc | null>(null); const [page, setPage] = useState<Page | null>(null);
  const [links, setLinks] = useState<Links | null>(null); const [q, setQ] = useState(""); const [draft, setDraft] = useState("");
  const [err, setErr] = useState<string | null>(null); const [loading, setLoading] = useState(true); const [msg, setMsg] = useState("");
  const load = useCallback(() => { setLoading(true); api<Doc[]>(`/wiki/documents?q=${encodeURIComponent(q)}`).then(setDocs).catch((e) => setErr(e.message)).finally(() => setLoading(false)); }, [q]);
  useEffect(load, [load]);
  const open = async (d: Doc) => {
    setSel(d); setMsg("");
    const p = await api<Page>(`/wiki/documents/${d.id}`); setPage(p); setDraft(p.latest_version?.content ?? p.live_version?.content ?? "");
    setLinks(await api<Links>(`/wiki/documents/${d.id}/links`).catch(() => null));
  };
  const act = async (fn: () => Promise<unknown>) => { try { await fn(); setMsg("Done"); load(); if (sel) await open(sel); } catch (e) { setMsg(e instanceof ApiFailure ? e.body.message : "Failed"); } };
  return (
    <Shell title="LLM Wiki">
      <div className="row"><input placeholder="Search pages" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search pages" /></div>
      <State loading={loading} error={err} empty={docs.length === 0}>
        <div className="row" style={{ alignItems: "flex-start" }}>
          <div className="glass" style={{ minWidth: 260 }}>
            {docs.map((d) => (<div key={d.id}><button onClick={() => open(d)}>{d.title}</button> <span className="badge wiki">{d.origin}</span> {!d.live && <span className="warn">not live</span>} {d.stale && <span className="warn">stale</span>}</div>))}
          </div>
          {sel && page && (
            <div className="glass" style={{ flex: 1 }}>
              <h2>{sel.title} <span className="muted">({sel.slug})</span></h2>
              <div className="solid"><pre>{page.rendered ?? "(no live version)"}</pre></div>
              {links && <p className="muted">Links: {links.links.map((l) => (l.resolved ? l.slug : `${l.slug} (unresolved)`)).join(", ") || "none"} · Backlinks: {links.backlinks.map((b) => b.slug).join(", ") || "none"}</p>}
              <textarea value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Editor" rows={10} />
              <div className="row">
                <button onClick={() => act(() => api(`/wiki/documents/${sel.id}`, { method: "PUT", body: { content: draft, base_version: page.latest_version?.number } }))}>Save draft</button>
                <button onClick={() => act(() => api(`/wiki/documents/${sel.id}/publish/${page.latest_version?.number}`, { method: "POST" }))}>Publish latest</button>
                <button className="danger" onClick={() => confirm(`Archive ${sel.slug}?`) && act(() => api(`/wiki/documents/${sel.id}/archive`, { method: "POST" }))}>Archive</button>
                <span role="status">{msg}</span>
              </div>
            </div>)}
        </div>
      </State>
    </Shell>
  );
}
