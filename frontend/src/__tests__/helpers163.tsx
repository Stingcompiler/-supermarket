/** خادم وهمي مشترك لاختبارات D-163 وD-164: مسارات ثابتة، وسجل بما أُرسل. */
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { SessionProvider } from "../session";

export interface Sent {
  method: string;
  url: string;
  body: Record<string, unknown>;
}

export const PRODUCT = {
  id: "p1",
  sku: "SUG",
  name_ar: "أرز",
  unit: { code: "pc", name_ar: "عبوة" },
  sale_price: 1500,
  is_weighed: false,
  stock_milli: 50_000,
  reorder_level_milli: 0,
  barcodes: [],
  units: [],
};

export const CUSTOMER = {
  id: "c1",
  name: "أحمد",
  phone: "0912",
  area: "",
  credit_allowed: true,
  credit_limit: 100_000,
  credit_days: 30,
  credit_suspended: false,
  receivable: 0,
  credit: 0,
};

export const SHIFT = {
  id: "s1",
  number: "SHF-000001",
  status: "open",
  opened_at: "2026-12-24T08:00:00Z",
  opened_by: "الكاشير",
  opened_by_id: "u1",
  opening_cash: 5000,
  sales_count: 0,
  sales_total: 0,
  cash_sales: 1500,
  collections_cash: 0,
  refunds: 0,
  expenses: 0,
  withdrawals: 0,
  supplier_payments: 0,
  credit_sales: 0,
  bank_pending: 0,
  bank_confirmed: 0,
  expected_cash: 6500,
};

export const SALE = {
  id: "sale1",
  number: "SAL-000009",
  status: "posted",
  total: 1500,
  posted_at: "2026-12-24T09:00:00Z",
  posted_by: "الكاشير",
  customer: null,
  lines: [],
  payments: [],
};

export function reply(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }));
}

export type Route = (r: Sent) => Promise<Response> | undefined;

export function fakeServer(route: Route, role = "owner", perms: string[] = []): Sent[] {
  const sent: Sent[] = [];
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const r: Sent = {
      method: init?.method ?? "GET",
      url: String(input),
      body: init?.body ? JSON.parse(String(init.body)) : {},
    };
    sent.push(r);
    const custom = route(r);
    if (custom) return custom;
    if (r.url === "/api/status/")
      return reply({
        mode: "store",
        reader: null,
        setup_completed: true,
        store_name: "بقالة",
        app_version: "0",
        accepting_writes: true,
      });
    if (r.url === "/api/auth/me/")
      return reply({
        user: {
          id: "u1",
          username: "u",
          display_name: "الموظف",
          role,
          role_label: "",
          language: "ar",
          has_pin: true,
          perms,
          is_active: true,
          discount_limit_permille: 1000,
        },
      });
    if (r.url === "/api/shift/current/") return reply({ shift: SHIFT });
    if (r.url.startsWith("/api/products/")) return reply([PRODUCT]);
    if (r.url.startsWith("/api/customers/")) return reply({ results: [CUSTOMER] });
    if (r.url.startsWith("/api/cash-outs/") || r.url === "/api/categories/") return reply([]);
    return reply({});
  });
  return sent;
}

export function show(screen: ReactNode, path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <SessionProvider>{screen}</SessionProvider>
    </MemoryRouter>,
  );
}
