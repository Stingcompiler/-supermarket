// شاشة المرتجع: بند الكرتونة يُدخل بالعبوة ويُرسل base_qty_milli، والقيمة المعروضة جواب الخادم (quote).
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SaleDetailScreen } from "../screens/SalesScreen";
import { SessionProvider } from "../session";

const quotes: unknown[] = [];

beforeEach(() => {
  quotes.length = 0;
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const json = (b: unknown, status = 200) =>
      Promise.resolve(new Response(JSON.stringify(b), { status }));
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
          total: 17000,
          posted_at: "2026-11-02T09:00:00Z",
          posted_by: "ك",
          customer: null,
          lines: [],
          payments: [],
        },
        lines: [
          {
            id: "l1",
            product: "سكر",
            unit: "كرتونة",
            base_unit: "عبوة",
            is_weighed: false,
            qty_milli: 1000,
            base_qty_milli: 12000,
            unit_factor_milli: 12000,
            returned_milli: 83,
            returnable_milli: 916,
            returnable_base_milli: 11000,
            unit_price: 17000,
            total: 17000,
            net_total: 17000,
            refunded: 1417,
          },
        ],
        unpaid: 0,
        refundable: 15583,
        pending_bank: 0,
        has_customer: false,
        returns: [],
      });
    if (url.endsWith("/return-quote/")) {
      quotes.push(JSON.parse(String(init?.body)));
      return json({ total: 1416, lines: [] });
    }
    return json({ overdue: { customers: 0 }, last_backup: null });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SaleDetailScreen return by pack", () => {
  it("enters packs for a carton line and shows the server's quote", async () => {
    render(
      <MemoryRouter initialEntries={["/sales/s1"]}>
        <SessionProvider>
          <Routes>
            <Route path="/sales/:id" element={<SaleDetailScreen />} />
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
    const input = await screen.findByLabelText("الكمية المرتجعة سكر");
    expect((input as HTMLInputElement).placeholder).toBe("11");
    fireEvent.change(input, { target: { value: "1" } });
    expect(await screen.findByText("1,416")).toBeTruthy();
    expect(quotes).toEqual([{ lines: [{ sale_line_id: "l1", base_qty_milli: 1000 }] }]);
  });
});
