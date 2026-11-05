// 3-U1: كل حركة تخرج من الدرج (مصروف، سحب، دفعة مورد نقدية) لها سطر في شاشة الوردية يفسّر النقد المتوقع.
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ShiftScreen } from "../screens/ShiftScreen";
import { SessionProvider } from "../session";

const SHIFT = {
  id: "s1",
  number: "SHF-000001",
  status: "open",
  opened_at: "2026-11-05T08:00:00Z",
  opened_by: "المالك",
  opened_by_id: "u",
  opening_cash: 500,
  sales_count: 0,
  sales_total: 0,
  cash_sales: 0,
  collections_cash: 0,
  refunds: 0,
  expenses: -200,
  withdrawals: 0,
  supplier_payments: -3000,
  credit_sales: 0,
  bank_pending: 0,
  bank_confirmed: 0,
  expected_cash: -2700,
};

function json(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ShiftScreen drawer lines", () => {
  it("shows supplier cash payments and expenses, hides zero withdrawals", async () => {
    vi.stubGlobal("fetch", (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/status/")
        return json({
          mode: "store",
          reader: null,
          setup_completed: true,
          store_name: "س",
          app_version: "0.1.0",
          accepting_writes: true,
        });
      if (url === "/api/auth/me/")
        return json({
          user: {
            id: "u",
            username: "o",
            display_name: "المالك",
            role: "owner",
            role_label: "مالك",
            language: "ar",
            has_pin: true,
            perms: [],
            is_active: true,
          },
        });
      if (url === "/api/shift/current/") return json({ shift: SHIFT });
      if (url.startsWith("/api/cash-outs/")) return json([]); // قائمة، وإلا انهارت لوحة المصروفات
      return json({ overdue: { customers: 0 }, last_backup: null, results: [] });
    });
    render(
      <MemoryRouter>
        <SessionProvider>
          <ShiftScreen />
        </SessionProvider>
      </MemoryRouter>,
    );
    expect(await screen.findByText("دفعات موردين نقداً")).toBeTruthy();
    expect(screen.getByText("مصروفات")).toBeTruthy();
    expect(screen.queryByText("سحب من الدرج")).toBeNull();
  });
});
