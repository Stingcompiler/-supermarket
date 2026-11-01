// التحويل المعلّق لا يظهر «مدفوعاً» ولا يخفض الدين المعروض.
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StatementScreen } from "../screens/StatementScreen";
import { SessionProvider } from "../session";

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }));
}

beforeEach(() => {
  vi.stubGlobal("fetch", (input: RequestInfo | URL) => {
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
    if (url.endsWith("/statement/"))
      return json({
        customer: {
          id: "c1",
          name: "أحمد",
          phone: "",
          area: "",
          credit_allowed: true,
          credit_limit: 10000,
          credit_days: 30,
          credit_suspended: false,
          receivable: 3000,
          credit: 0,
          pending_bank: 3000,
          overdue: 0,
        },
        rows: [
          {
            sequence: 5,
            type: "entry",
            kind: "sale",
            amount: 3000,
            ref: "SAL-000001",
            at: "2026-11-02T09:00:00Z",
            balance_after: 3000,
          },
        ],
        pending_transfers: [
          {
            id: "pp",
            sale_number: "SAL-000001",
            amount: 3000,
            reference: "BK-9",
            received_by: "",
            at: "2026-11-02T09:00:00Z",
          },
        ],
        open_entries: [],
      });
    if (url === "/api/dashboard/") return json({ overdue: { customers: 0 }, last_backup: null });
    return json({});
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("StatementScreen", () => {
  it("shows a pending transfer as pending, keeps the debt, and hides confirm from cashiers", async () => {
    render(
      <MemoryRouter initialEntries={["/customers/c1"]}>
        <SessionProvider>
          <Routes>
            <Route path="/customers/:id" element={<StatementScreen />} />
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
    expect(await screen.findByText("BK-9")).toBeTruthy();
    expect(screen.getAllByText("تحويل بانتظار التأكيد").length).toBeGreaterThan(0);
    expect(screen.queryByText(/مدفوع/)).toBeNull();
    expect(screen.queryByText("تأكيد التحويل")).toBeNull(); // الكاشير لا يؤكد
    const balanceCard = screen.getByText("الرصيد").closest(".metric");
    expect(balanceCard?.textContent).toContain("3,000");
  });
});
