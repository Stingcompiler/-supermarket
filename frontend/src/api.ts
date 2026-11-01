/** طلبات الخادم المحلي. أي رد غير مؤكد يُعامل كفشل؛ لا نجاح يُفترض. */

export interface Health {
  status: "ok" | "shutting_down";
  app_version: string;
  schema_version: number;
  run_id: string;
  db_ok: boolean;
  data_dir: string;
}

export interface Printer {
  id: string;
  name: string;
  kind: "system" | "file";
}

export interface PrintResult {
  ok: boolean;
  detail: string;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number | null,
  ) {
    super(message);
  }
}

const TIMEOUT_MS = 4000;

function csrfToken(): string {
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  timeoutMs = TIMEOUT_MS,
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let resp: Response;
  try {
    resp = await fetch(path, {
      credentials: "same-origin",
      ...init,
      signal: controller.signal,
      headers: { Accept: "application/json", ...(init.headers ?? {}) },
    });
  } catch (err) {
    throw new ApiError(err instanceof Error ? err.message : String(err), null);
  } finally {
    clearTimeout(timer);
  }
  const body: unknown = await resp.json().catch(() => null);
  if (!resp.ok) {
    const detail =
      body && typeof body === "object" && "detail" in body ? String(body.detail) : resp.statusText;
    throw new ApiError(detail || `HTTP ${resp.status}`, resp.status);
  }
  return body as T;
}

export const api = {
  health: () => request<Health>("/health/"),
  printers: () => request<Printer[]>("/api/printers/"),
  printTest: (printer_id: string, paper_mm: 58 | 80) =>
    request<PrintResult>(
      "/api/print-test/",
      {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
        body: JSON.stringify({ printer_id, paper_mm }),
      },
      30000,
    ),
};
