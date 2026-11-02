// المرتجع: لا يُرسل رد نقدي يتجاوز المدفوع القابل للرد، والتسوية يجب أن تساوي القيمة.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SaleDetailScreen } from "../screens/SalesScreen";
import { SessionProvider } from "../session";

const posts: string[] = [];

beforeEach(() => {
  posts.length = 0;
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const json = (b: unknown) => Promise.resolve(new Response(JSON.stringify(b), { status: 200 }));
    if (init?.method === "POST") posts.push(url);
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
          username: "m",
          display_name: "م",
          role: "manager",
          role_label: "مدير",
          language: "ar",
          has_pin: true,
          perms: ["sale.return"],
          is_active: true,
        },
      });
    if (url.endsWith("/return-info/"))
      return json({
        sale: {
          id: "s1",
          number: "SAL-000001",
          status: "posted",
          total: 6000,
          posted_at: "2026-11-02T09:00:00Z",
          posted_by: "ك",
          customer: { id: "c", name: "أحمد" },
          lines: [],
          payments: [],
        },
        lines: [
          {
            id: "l1",
            product: "سكر",
            unit: "عبوة",
            is_weighed: false,
            qty_milli: 4000,
            returned_milli: 0,
            returnable_milli: 4000,
            unit_price: 1500,
            total: 6000,
          },
        ],
        unpaid: 4000,
        refundable: 2000,
        pending_bank: 0,
        has_customer: true,
        returns: [],
      });
    return json({ overdue: { customers: 0 }, last_backup: null });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SaleDetailScreen return", () => {
  it("blocks a cash refund above the refundable paid amount", async () => {
    render(
      <MemoryRouter initialEntries={["/sales/s1"]}>
        <SessionProvider>
          <Routes>
            <Route path="/sales/:id" element={<SaleDetailScreen />} />
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
    fireEvent.change(await screen.findByLabelText("الكمية المرتجعة سكر"), {
      target: { value: "2" },
    });
    fireEvent.change(screen.getByLabelText("سبب المرتجع"), { target: { value: "تالف" } });
    fireEvent.change(screen.getByLabelText(/^رد نقدي/), { target: { value: "3000" } });
    fireEvent.click(screen.getByText("اعتماد المرتجع"));
    expect(await screen.findByText("لا نقد ولا رصيد يخرج مقابل بضاعة لم تُسدَّد")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/^رد نقدي/), { target: { value: "1000" } });
    fireEvent.click(screen.getByText("اعتماد المرتجع"));
    expect(await screen.findByText("مجموع التسوية يجب أن يساوي قيمة المرتجع")).toBeTruthy();
    expect(posts.filter((u) => u.includes("/returns/"))).toHaveLength(0);
  });
});
