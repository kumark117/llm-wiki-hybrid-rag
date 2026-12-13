"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ApiFailure, login } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [username, setU] = useState("admin"); const [password, setP] = useState(""); const [err, setErr] = useState<string | null>(null);
  return (
    <main style={{ marginLeft: 0, maxWidth: 420, margin: "10vh auto" }}>
      <form className="glass raised" onSubmit={async (e) => {
        e.preventDefault(); setErr(null);
        try { const me = await login(username, password); router.push(me.role === "admin" ? "/" : "/ask"); }
        catch (x) { setErr(x instanceof ApiFailure ? x.body.message : "Login failed"); }
      }}>
        <h1>Sign in</h1>
        <div className="row"><label>User <select value={username} onChange={(e) => setU(e.target.value)}><option>admin</option><option>user</option></select></label></div>
        <div className="row"><label>Password <input type="password" value={password} onChange={(e) => setP(e.target.value)} autoFocus /></label></div>
        {err && <p className="err" role="alert">{err}</p>}
        <button type="submit">Sign in</button>
      </form>
    </main>
  );
}
