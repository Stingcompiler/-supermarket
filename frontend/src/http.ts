/** طلبات API العامة: CSRF، مفتاح التكرار، مهلة، وأخطاء موحدة. لا نجاح يُفترض. */

export const RESTART_REQUIRED_EVENT = "raf:restart-required";

export class HttpError extends Error {
  constructor(
    message: string,
    readonly status: number | null,
    readonly body: Record<string, unknown> = {},
  ) {
    super(message);
  }
  get code(): string {
    return typeof this.body.error === "string" ? this.body.error : "";
  }
}

function csrfToken(): string {
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

export function newKey(): string {
  return crypto.randomUUID();
}

interface Opts {
  method?: string;
  body?: unknown;
  key?: string;
  timeoutMs?: number;
}

export async function http<T>(path: string, opts: Opts = {}): Promise<T> {
  const method = opts.method ?? (opts.body !== undefined ? "POST" : "GET");
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    headers["X-CSRFToken"] = csrfToken();
    if (opts.key) headers["Idempotency-Key"] = opts.key;
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), opts.timeoutMs ?? 15000);
  let resp: Response;
  try {
    resp = await fetch(path, {
      method,
      headers,
      credentials: "same-origin",
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: controller.signal,
    });
  } catch (err) {
    throw new HttpError(err instanceof Error ? err.message : String(err), null);
  } finally {
    clearTimeout(timer);
  }
  const body = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
  if (!resp.ok) {
    const detail = typeof body.detail === "string" ? body.detail : firstFieldError(body);
    if (resp.status === 503 && body.error === "restart_required") {
      // كل الشاشات تُغطّى برسالة «أعد التشغيل» (ConnectionGuard)؛ السبب: استعادة ناجحة أو رجوع
      // ناقص بعد فاشلة (5-Z2)
      window.dispatchEvent(new CustomEvent(RESTART_REQUIRED_EVENT, { detail: body.reason }));
    }
    throw new HttpError(detail || `HTTP ${resp.status}`, resp.status, body);
  }
  return body as T;
}

function firstFieldError(body: Record<string, unknown>): string {
  for (const [field, value] of Object.entries(body)) {
    if (Array.isArray(value) && value.length) return `${field}: ${String(value[0])}`;
  }
  return "";
}

export const get = <T>(path: string) => http<T>(path);
export const post = <T>(path: string, body: unknown = {}, key?: string, timeoutMs?: number) =>
  http<T>(path, { method: "POST", body, key, timeoutMs });
export const put = <T>(path: string, body: unknown) => http<T>(path, { method: "PUT", body });
export const patch = <T>(path: string, body: unknown) => http<T>(path, { method: "PATCH", body });
export const del = <T>(path: string) => http<T>(path, { method: "DELETE" });
