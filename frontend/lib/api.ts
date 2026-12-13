// Typed API client. Every call goes through Next's rewrite so the HttpOnly session cookie stays same-origin.
export type Role = "admin" | "user";
export interface Me { username: string; role: Role }
export interface ApiError { code: string; message: string; request_id: string | null; details: Record<string, unknown> }

const CSRF_KEY = "csrf";
export const setCsrf = (t: string) => sessionStorage.setItem(CSRF_KEY, t);
export const getCsrf = () => (typeof window === "undefined" ? "" : sessionStorage.getItem(CSRF_KEY) ?? "");

export class ApiFailure extends Error {
  constructor(public status: number, public body: ApiError) { super(body.message); }
}

export async function api<T = unknown>(path: string, init: { method?: string; body?: unknown; idempotencyKey?: string } = {}): Promise<T> {
  const method = init.method ?? "GET";
  const headers: Record<string, string> = {};
  if (init.body !== undefined) headers["content-type"] = "application/json";
  if (method !== "GET") headers["x-csrf-token"] = getCsrf();
  if (init.idempotencyKey) headers["idempotency-key"] = init.idempotencyKey;
  const res = await fetch(`/api/v1${path}`, { method, headers, credentials: "same-origin", body: init.body === undefined ? undefined : JSON.stringify(init.body) });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({ code: "http_error", message: res.statusText, request_id: null, details: {} }))) as ApiError;
    throw new ApiFailure(res.status, body);
  }
  return (await res.json()) as T;
}

export async function login(username: string, password: string): Promise<Me> {
  const r = await api<Me & { csrf_token: string }>("/auth/login", { method: "POST", body: { username, password } });
  setCsrf(r.csrf_token);
  return { username: r.username, role: r.role };
}

/** Read an SSE stream from a POST endpoint, calling onEvent for each `event:`/`data:` pair. */
export async function streamPost(path: string, body: unknown, onEvent: (event: string, data: unknown) => void): Promise<void> {
  const res = await fetch(`/api/v1${path}`, { method: "POST", credentials: "same-origin",
    headers: { "content-type": "application/json", "x-csrf-token": getCsrf(), accept: "text/event-stream" }, body: JSON.stringify(body) });
  if (!res.ok || !res.body) throw new ApiFailure(res.status, (await res.json().catch(() => ({ code: "http_error", message: res.statusText, request_id: null, details: {} }))) as ApiError);
  const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = "";
  for (;;) {
    const { value, done } = await reader.read(); if (done) break;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      let ev = "message", data = "";
      for (const line of chunk.split("\n")) { if (line.startsWith("event:")) ev = line.slice(6).trim(); else if (line.startsWith("data:")) data += line.slice(5).trim(); }
      if (data) onEvent(ev, JSON.parse(data));
    }
  }
}
