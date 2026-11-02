// رصيد غير كافٍ: يفتح اعتماد المشرف فقط إن سمح المتجر بالسالب؛ وإلا فشل صريح مع بقاء السلة.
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
  stock_milli: 1000,
  reorder_level_milli: 0,
  barcodes: [],
  units: [],
};
const SHIFT = {
  id: "s1",
  number: "SHF-000001",
  status: "open",
  opened_at: "2026-11-02T08:00:00Z",
  opened_by: "ك",
  opened_by_id: "u1",
  opening_cash: 0,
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
  expected_cash: 0,
};

function setup(allowNegative: boolean) {
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const json = (b: unknown, s = 200) =>
      Promise.resolve(new Response(JSON.stringify(b), { status: s }));
    if (url === "/api/status/")
      return json({
        mode: "store",
        reader: null,
        setup_completed: true,
        store_name: "س",
        app_version: "0.1.0",
        accepting_writes: true,
        allow_negative_stock: allowNegative,
      });
    if (url === "/api/auth/me/")
      return json({
        user: {
          id: "u1",
          username: "c",
          display_name: "ك",
          role: "cashier",
          role_label: "كاشير",
          language: "ar",
          has_pin: true,
          perms: ["sale.post"],
          is_active: true,
        },
      });
    if (url === "/api/products/") return json([PRODUCT]);
    if (url === "/api/shift/current/") return json({ shift: SHIFT });
    if (url === "/api/auth/users/")
      return json([{ username: "m", display_name: "المدير", role: "manager" }]);
    if (url === "/api/sales/" && init?.method === "POST")
      return json({ error: "insufficient_stock", detail: "الكمية غير متوفرة: سكر" }, 422);
    return json({});
  });
}

async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(20);
  });
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function sellTwo() {
  render(
    <MemoryRouter>
      <SessionProvider>
        <PosScreen />
      </SessionProvider>
    </MemoryRouter>,
  );
  await flush();
  fireEvent.click(screen.getByText("سكر"));
  fireEvent.click(screen.getByLabelText("+"));
  fireEvent.click(screen.getByText("إتمام البيع"));
  await flush();
}

describe("negative stock at the POS", () => {
  it("opens supervisor approval when the store allows negative stock", async () => {
    setup(true);
    await sellTwo();
    expect(screen.getByText("بيع برصيد غير كافٍ")).toBeTruthy();
  });

  it("shows a plain failure and keeps the cart when it does not", async () => {
    setup(false);
    await sellTwo();
    expect(screen.queryByText("بيع برصيد غير كافٍ")).toBeNull();
    expect(screen.getByText("الكمية غير متوفرة: سكر")).toBeTruthy();
    expect(screen.getByText("السلة كما هي؛ صحّح ثم أعد المحاولة.")).toBeTruthy();
  });
});
