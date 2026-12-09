export class ApiError extends Error {
  status: number;
  code?: string;
  extra?: Record<string, unknown>;
  constructor(status: number, message: string, code?: string, extra?: Record<string, unknown>) {
    super(message);
    this.status = status;
    this.code = code;
    this.extra = extra;
  }
}

type Opts = { method?: string; body?: unknown; form?: FormData; query?: Record<string, string | number | boolean | null | undefined> };

export async function api<T = any>(path: string, opts: Opts = {}): Promise<T> {
  let url = path.startsWith("/api") ? path : `/api${path}`;
  if (opts.query) {
    const qs = new URLSearchParams();
    Object.entries(opts.query).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    });
    const s = qs.toString();
    if (s) url += `?${s}`;
  }
  const init: RequestInit = { method: opts.method || (opts.body || opts.form ? "POST" : "GET"), credentials: "same-origin" };
  if (opts.form) init.body = opts.form;
  else if (opts.body !== undefined) {
    init.body = JSON.stringify(opts.body);
    init.headers = { "Content-Type": "application/json" };
  }
  const res = await fetch(url, init);
  if (res.status === 401 && typeof window !== "undefined" && !url.startsWith("/api/auth/")) {
    window.location.href = "/login";
  }
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) {
    if (res.status === 403 && data?.code === "mfa_obrigatorio" && typeof window !== "undefined" && !window.location.pathname.startsWith("/conta")) {
      window.location.href = "/conta?mfa=1";
    }
    const msg = typeof data?.detail === "string" ? data.detail : "Não foi possível concluir a operação.";
    throw new ApiError(res.status, msg, data?.code, data?.extra);
  }
  return data as T;
}

/** Baixa um arquivo da API (PDF, XML...). Em erro, lança ApiError com a mensagem do servidor. */
export async function download(path: string, fallbackName: string): Promise<void> {
  const url = path.startsWith("/api") ? path : `/api${path}`;
  const res = await fetch(url, { credentials: "same-origin" });
  if (!res.ok) {
    let msg = "Não foi possível baixar o arquivo.";
    try { const d = await res.json(); if (typeof d?.detail === "string") msg = d.detail; } catch {}
    throw new ApiError(res.status, msg);
  }
  const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || fallbackName;
  const href = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = href; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(href), 10000);
}
