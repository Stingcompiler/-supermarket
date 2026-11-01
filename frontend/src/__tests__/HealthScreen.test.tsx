// الوحدة 1.13: الواجهة تكتشف انقطاع الخادم المحلي ولا تعلن نجاح عملية غير مؤكدة.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HealthScreen, POLL_MS } from "../screens/HealthScreen";

const HEALTH = {
  status: "ok",
  app_version: "0.1.0",
  schema_version: 1,
  run_id: "a".repeat(32),
  db_ok: true,
  data_dir: "/tmp/raf",
};

type Handler = (url: string, init?: RequestInit) => Promise<Response>;
let serverUp = true;
let printHandler: Handler | null = null;

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }));
}

const fakeFetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  if (!serverUp) return Promise.reject(new TypeError("Failed to fetch"));
  if (url === "/health/") return json(HEALTH);
  if (url === "/api/printers/") return json([{ id: "file:/tmp", name: "ملف", kind: "file" }]);
  if (url === "/api/print-test/" && printHandler) return printHandler(url, init);
  return json({ detail: "not found" }, 404);
});

async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10);
  });
}

beforeEach(() => {
  serverUp = true;
  printHandler = null;
  vi.useFakeTimers();
  vi.stubGlobal("fetch", fakeFetch);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("HealthScreen", () => {
  it("يعرض الحالة عند عمل الخادم", async () => {
    render(<HealthScreen />);
    await flush();
    expect(screen.getByText("يعمل")).toBeTruthy();
    expect(screen.getByText("0.1.0")).toBeTruthy();
  });

  it("يعرض «تعذر الاتصال المحلي» عند توقف الخادم ثم يعود بإعادة المحاولة", async () => {
    render(<HealthScreen />);
    await flush();
    serverUp = false;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS + 10);
    });
    expect(screen.getByText("تعذر الاتصال المحلي")).toBeTruthy();
    expect(screen.getByText("نسخ تقرير التشخيص")).toBeTruthy();
    expect(screen.queryByText("يعمل")).toBeNull();

    serverUp = true;
    fireEvent.click(screen.getByText("إعادة المحاولة"));
    await flush();
    expect(screen.getByText("يعمل")).toBeTruthy();
  });

  it("لا يعلن نجاح الطباعة إن انقطع الخادم أثناء الطلب", async () => {
    printHandler = () => Promise.reject(new TypeError("Failed to fetch"));
    render(<HealthScreen />);
    await flush();
    fireEvent.click(screen.getByText("طباعة فاتورة تجريبية"));
    await flush();
    expect(screen.queryByText("أُرسلت الفاتورة التجريبية إلى الطابعة.")).toBeNull();
    expect(screen.getByText("لم يصل رد من الخادم؛ لا نعرف إن طُبعت الفاتورة.")).toBeTruthy();
  });

  it("يعرض نص خطأ الطابعة الحقيقي", async () => {
    printHandler = () => json({ ok: false, detail: "lp: printer not found" }, 502);
    render(<HealthScreen />);
    await flush();
    fireEvent.click(screen.getByText("طباعة فاتورة تجريبية"));
    await flush();
    expect(screen.getByText("فشلت الطباعة")).toBeTruthy();
    expect(screen.getByText("lp: printer not found")).toBeTruthy();
  });
});
