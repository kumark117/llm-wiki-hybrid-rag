"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { api, type Me } from "@/lib/api";

const NAV: { href: string; label: string; admin?: boolean }[] = [
  { href: "/", label: "Dashboard", admin: true }, { href: "/ask", label: "Ask" }, { href: "/wiki", label: "LLM Wiki" }, { href: "/wiki-build", label: "Wiki builder", admin: true },
  { href: "/repository", label: "Repository & Indexing", admin: true }, { href: "/evaluation", label: "Evaluation" },
  { href: "/jobs", label: "Jobs", admin: true }, { href: "/logs", label: "Logs & Traces", admin: true },
  { href: "/wiki-activity", label: "Wiki Activity", admin: true }, { href: "/settings", label: "Settings", admin: true },
  { href: "/history", label: "History" },
];

/** Page frame: glass navigation, role-aware links, and a login guard. */
export default function Shell({ title, children }: { title: string; children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const path = usePathname(); const router = useRouter();
  useEffect(() => { api<Me>("/auth/me").then(setMe).catch(() => router.push("/login")); }, [router]);
  if (!me) return <main><div className="glass" role="status">Loading…</div></main>;
  return (
    <>
      <nav className="side glass" aria-label="Main">
        <strong>LLM Wiki · Hybrid RAG</strong>
        {NAV.filter((n) => !n.admin || me.role === "admin").map((n) => (
          <Link key={n.href} href={n.href} className={path === n.href ? "active" : ""}>{n.label}</Link>))}
        <span className="muted" style={{ marginTop: "auto" }}>{me.username} ({me.role})</span>
        <button onClick={async () => { await api("/auth/logout", { method: "POST" }); router.push("/login"); }}>Log out</button>
      </nav>
      <main><DebugBanner /><h1>{title}</h1>{children}</main>
    </>
  );
}

/** Small helper for the loading / empty / error states every screen needs. */
export function State({ loading, error, empty, children }: { loading: boolean; error: string | null; empty?: boolean; children: ReactNode }) {
  if (loading) return <div className="glass" role="status">Loading…</div>;
  if (error) return <div className="glass err" role="alert">{error}</div>;
  if (empty) return <div className="glass muted">Nothing here yet.</div>;
  return <>{children}</>;
}

/** Banner shown while local debug capture is on (full prompt/answer text may be stored in traces). */
export function DebugBanner() {
  const [on, setOn] = useState(false);
  useEffect(() => { const t = () => api<{ debug_capture: boolean }>("/observability/status").then((r) => setOn(r.debug_capture)).catch(() => undefined); t(); const i = setInterval(t, 15000); return () => clearInterval(i); }, []);
  return on ? <div className="glass warn" role="alert" style={{ position: "fixed", top: 8, right: 8, zIndex: 10 }}>Debug capture is ON: question and answer text is being stored in traces</div> : null;
}
