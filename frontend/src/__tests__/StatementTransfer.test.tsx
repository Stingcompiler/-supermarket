// المرحلة 7، الدفعة 4: تأكيد التحويل المعلّق عبر نافذة تعرض أثره؛ لا طلب قبل التأكيد.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StatementScreen } from "../screens/StatementScreen";
import { SessionProvider } from "../session";

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }));
}

const posts: string[] = [];

beforeEach(() => {
  posts.length = 0;
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (init?.method === "POST") {
      posts.push(url);
      return json({ ok: true });
    }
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
          username: "mgr",
          display_name: "الكاشير",
          role: "manager",
          role_label: "مدير",
          language: "ar",
          has_pin: true,
          perms: ["bank.confirm"],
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

describe("StatementScreen transfer decision", () => {
  it("opens a confirmation window with the effect, and posts only after confirming", async () => {
    render(
      <MemoryRouter initialEntries={["/customers/c1"]}>
        <SessionProvider>
          <Routes>
            <Route path="/customers/:id" element={<StatementScreen />} />
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "تأكيد التحويل" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("BK-9");
    expect(dialog.textContent).toContain("يُطفأ هذا المبلغ من دين العميل");
    expect(posts).toEqual([]);
    const buttons = Array.from(dialog.querySelectorAll("button")).filter(
      (b) => b.textContent === "تأكيد التحويل",
    );
    fireEvent.click(buttons[0]);
    await screen.findByText("أُكّد التحويل وأُطفئ ما يقابله من الدين.");
    expect(posts).toEqual(["/api/bank-payments/pp/decision/"]);
  });
});
