export async function api<T = any>(path: string, opts: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = opts;
  const init: RequestInit = { ...rest };
  if (json !== undefined) {
    init.body = JSON.stringify(json);
    init.headers = { "Content-Type": "application/json", ...(rest.headers || {}) };
  }
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = `${r.status}`;
    try {
      const j = await r.json();
      msg = j.detail || JSON.stringify(j);
    } catch {
      /* not json */
    }
    throw new Error(msg);
  }
  const ct = r.headers.get("content-type") || "";
  return (ct.includes("json") ? r.json() : r.text()) as Promise<T>;
}

export const get = <T = any>(p: string) => api<T>(p);
export const post = <T = any>(p: string, json?: unknown) => api<T>(p, { method: "POST", json: json ?? {} });
export const put = <T = any>(p: string, json?: unknown) => api<T>(p, { method: "PUT", json: json ?? {} });
export const patch = <T = any>(p: string, json?: unknown) => api<T>(p, { method: "PATCH", json: json ?? {} });
export const del = <T = any>(p: string) => api<T>(p, { method: "DELETE" });

/** POST that answers with server-sent events; calls onEvent for each JSON event. */
export async function streamPost(path: string, body: unknown, onEvent: (ev: any) => void, signal?: AbortSignal): Promise<void> {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  if (!r.ok || !r.body) {
    let msg = `${r.status}`;
    try {
      msg = (await r.json()).detail || msg;
    } catch {
      /* ignore */
    }
    throw new Error(msg);
  }
  const reader = r.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const raw = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of raw.split("\n")) {
        if (line.startsWith("data:")) {
          try {
            onEvent(JSON.parse(line.slice(5).trim()));
          } catch {
            /* ignore malformed */
          }
        }
      }
    }
  }
}

export async function uploadPdf(file: File): Promise<any> {
  const fd = new FormData();
  fd.append("file", file);
  return api("/api/documents", { method: "POST", body: fd });
}
