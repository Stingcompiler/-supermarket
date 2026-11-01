// نتائج البيع الثلاث فقط: نجاح برقم، فشل مع بقاء السلة، أو «نتحقق» مع إعادة الطلب بنفس المفتاح.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PosScreen } from "../screens/pos/PosScreen";
import { SessionProvider } from "../session";

const PRODUCT = {
  id: "p1",
  sku: "SUG",
  name_ar: "سكر",
  unit: { code: "pc", name_ar: "عبوة" },
  sale_price: 1500,
  is_weighed: false,
  stock_milli: 20000,
  reorder_level_milli: 0,
  barcodes: ["625"],
  units: [],
};
const SHIFT = {
  id: "s1",
  number: "SHF-000001",
  status: "open",
  opened_at: "2026-11-02T08:00:00Z",
  opened_by: "الكاشير",
  opened_by_id: "u1",
  opening_cash: 5000,
  sales_count: 0,
  sales_total: 0,
  cash_sales: 0,
  collections_cash: 0,
  refunds: 0,
  expenses: 0,
  withdrawals: 0,
  credit_sales: 0,
  bank_pending: 0,
  bank_confirmed: 0,
  expected_cash: 5000,
};
const SALE = {
  id: "sale1",
  number: "SAL-000001",
  status: "posted",
  total: 1500,
  posted_at: "2026-11-02T09:00:00Z",
  posted_by: "الكاشير",
  customer: null,
  lines: [],
  payments: [],
};

let saleResponses: Array<() => Promise<Response>> = [];
const saleKeys: string[] = [];

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }));
}

const fakeFetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  if (url === "/api/status/")
    return json({
      mode: "store",
      reader: null,
      setup_completed: true,
      store_name: "بقالة",
      app_version: "0.1.0",
      accepting_writes: true,
    });
  if (url === "/api/auth/me/")
    return json({
      user: {
        id: "u1",
        username: "cash",
        display_name: "الكاشير",
        role: "cashier",
        role_label: "كاشير",
        language: "ar",
        has_pin: true,
      },
    });
  if (url === "/api/products/") return json([PRODUCT]);
  if (url === "/api/shift/current/") return json({ shift: SHIFT });
  if (url === "/api/sales/" && init?.method === "POST") {
    saleKeys.push(String((init.headers as Record<string, string>)["Idempotency-Key"]));
    const next = saleResponses.shift();
    return next ? next() : json({ detail: "unexpected" }, 500);
  }
  if (url.startsWith("/health/")) return json({ db_ok: true });
  return json({}, 200);
});

async function flush(ms = 20) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function renderPos() {
  render(
    <MemoryRouter>
      <SessionProvider>
        <PosScreen />
      </SessionProvider>
    </MemoryRouter>,
  );
  await flush();
  fireEvent.click(screen.getByText("سكر"));
  await flush();
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", fakeFetch);
  saleResponses = [];
  saleKeys.length = 0;
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("PosScreen sale outcomes", () => {
  it("success shows the server's invoice number and total", async () => {
    saleResponses.push(() => json({ sale: SALE, result: { number: "SAL-000001" } }, 201));
    await renderPos();
    fireEvent.click(screen.getByText("إتمام البيع"));
    await flush();
    expect(screen.getByText("تم حفظ الفاتورة SAL-000001")).toBeTruthy();
    expect(screen.getByText("بيع جديد")).toBeTruthy();
  });

  it("server rejection keeps the cart and shows the real reason", async () => {
    saleResponses.push(() =>
      json({ error: "insufficient_stock", detail: "الكمية غير متوفرة: سكر" }, 422),
    );
    await renderPos();
    fireEvent.click(screen.getByText("إتمام البيع"));
    await flush();
    expect(screen.getByText("لم تُحفظ الفاتورة")).toBeTruthy();
    expect(screen.getByText("الكمية غير متوفرة: سكر")).toBeTruthy();
    expect(screen.getAllByText("سكر").length).toBeGreaterThan(1); // البند ما زال في السلة
  });

  it("no reply → 'checking' and retries with the SAME idempotency key until a definite answer", async () => {
    saleResponses.push(() => Promise.reject(new TypeError("Failed to fetch")));
    saleResponses.push(() => json({ sale: SALE, result: {}, replayed: true }, 200));
    await renderPos();
    fireEvent.click(screen.getByText("إتمام البيع"));
    await flush();
    expect(screen.getByText("نتحقق من حفظ الفاتورة. لا تكرر العملية.")).toBeTruthy();
    expect(screen.queryByText(/تم حفظ الفاتورة/)).toBeNull();
    await flush(2500);
    expect(screen.getByText("تم حفظ الفاتورة SAL-000001")).toBeTruthy();
    expect(saleKeys).toHaveLength(2);
    expect(saleKeys[0]).toBe(saleKeys[1]);
  });

  it("credit limit rejection opens the supervisor approval instead of failing", async () => {
    saleResponses.push(() => json({ error: "credit_limit_exceeded", detail: "تجاوز السقف" }, 422));
    await renderPos();
    // نقد افتراضياً؛ هذا الرد يُحاكي رفض الخادم فقط
    fireEvent.click(screen.getByText("إتمام البيع"));
    await flush();
    expect(screen.getByText("طلب اعتماد مشرف")).toBeTruthy();
  });
});
