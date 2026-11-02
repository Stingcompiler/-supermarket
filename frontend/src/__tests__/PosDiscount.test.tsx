// خصم الفاتورة في نقطة البيع: حد الدور يُعرض، الخصم يُرسَل، والرفض يفتح نافذة اعتماد الخصم.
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

let saleResponses: Array<() => Promise<Response>> = [];
const saleKeys: string[] = [];
const saleBodies: Record<string, unknown>[] = [];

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
        discount_limit_permille: 50,
      },
    });
  if (url === "/api/products/") return json([PRODUCT]);
  if (url === "/api/shift/current/") return json({ shift: SHIFT });
  if (url === "/api/sales/" && init?.method === "POST") {
    saleKeys.push(String((init.headers as Record<string, string>)["Idempotency-Key"]));
    saleBodies.push(JSON.parse(String(init.body)));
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
  saleBodies.length = 0;
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("POS invoice discount", () => {
  it("lowers the total, warns above the role limit, sends the discount, and asks for approval", async () => {
    await renderPos();
    // سعر 1,500 × 1؛ حد الكاشير 5٪ = 75
    expect(screen.getByText(/حدّك دون اعتماد/).textContent).toContain("75");
    fireEvent.change(screen.getByLabelText("خصم الفاتورة"), { target: { value: "100" } });
    await flush();
    expect(screen.getByText("فوق حدّك — يحتاج اعتماد مشرف")).toBeTruthy();
    expect(document.querySelector(".invoice-total")?.textContent).toContain("1,400");
    saleResponses.push(() =>
      json(
        {
          error: "discount_over_limit",
          detail: "الخصم فوق حد الدور ويحتاج اعتماد مشرف",
          discount_limit_permille: 50,
        },
        422,
      ),
    );
    fireEvent.click(screen.getByText("إتمام البيع"));
    await flush(50);
    expect(saleBodies[0].discount).toBe(100);
    expect(screen.getByText("اعتماد خصم فوق الحد")).toBeTruthy();
  });

  it("rejects a discount larger than the total before sending anything", async () => {
    await renderPos();
    fireEvent.change(screen.getByLabelText("خصم الفاتورة"), { target: { value: "5000" } });
    await flush();
    fireEvent.click(screen.getByText("إتمام البيع"));
    await flush(50);
    expect(saleBodies).toEqual([]);
    expect(screen.getAllByText("الخصم عدد صحيح لا يتجاوز الإجمالي").length).toBeGreaterThan(0);
  });
});
