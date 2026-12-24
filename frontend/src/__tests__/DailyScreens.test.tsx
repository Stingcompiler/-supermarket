/** العدّ قبل كشف المتوقع، صفحات الأصناف، تعديل المورد، والمرجع المكرر في كشف العميل. */
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProductsScreen } from "../screens/ProductsScreen";
import { ShiftScreen } from "../screens/ShiftScreen";
import { StatementScreen } from "../screens/StatementScreen";
import { SupplierScreen } from "../screens/SupplierScreen";
import { normalize } from "../textnorm";
import { CUSTOMER, fakeServer, PRODUCT, reply, SHIFT, show } from "./helpers163";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const HIDDEN = {
  ...SHIFT,
  cash_sales: null,
  collections_cash: null,
  refunds: null,
  expenses: null,
  withdrawals: null,
  supplier_payments: null,
  expected_cash: null,
};

describe("shift close", () => {
  it("cashier confirms the count before seeing the expected cash", async () => {
    const sent = fakeServer((r) => {
      if (r.url === "/api/shift/current/") return reply({ shift: HIDDEN });
      if (r.url === "/api/shift/s1/count/") return reply({ shift: SHIFT, difference: -500 });
      return undefined;
    }, "cashier");
    show(<ShiftScreen />);
    const counted = (await screen.findByLabelText("النقد المعدود")) as HTMLInputElement;
    expect(screen.queryByText("النقد المتوقع")).toBeNull();
    expect(screen.queryByText("6,500")).toBeNull();
    fireEvent.change(counted, { target: { value: "6000" } });
    expect(screen.queryByText(/-500/)).toBeNull(); // الكتابة وحدها لا تكشف الفرق
    fireEvent.click(screen.getByText("تثبيت العدّ وإظهار الفرق"));
    expect(await screen.findByText("6,500")).toBeTruthy();
    expect(sent.find((r) => r.url.endsWith("/count/"))?.body).toEqual({ counted_cash: 6000 });
    expect(counted.disabled).toBe(true);
    fireEvent.click(screen.getByText("إعادة العدّ"));
    expect(screen.queryByText("6,500")).toBeNull();
  });

  it("owner still sees the expected cash directly", async () => {
    fakeServer(() => undefined);
    show(<ShiftScreen />);
    expect(await screen.findByText("6,500")).toBeTruthy();
    expect(screen.queryByText("تثبيت العدّ وإظهار الفرق")).toBeNull();
  });
});

describe("products", () => {
  it("loads the next page and asks the server for the category", async () => {
    const rows = (from: number, n: number) =>
      Array.from({ length: n }, (_, i) => ({
        ...PRODUCT,
        id: `p${from + i}`,
        name_ar: `صنف ${from + i}`,
      }));
    const sent = fakeServer((r) => {
      if (r.url === "/api/categories/") return reply([{ id: "cat1", name_ar: "بهارات" }]);
      if (r.url.includes("category=cat1")) return reply(rows(500, 1));
      if (r.url.includes("offset=60")) return reply(rows(60, 5));
      if (r.url.startsWith("/api/products/")) return reply(rows(0, 60));
      return undefined;
    });
    show(<ProductsScreen />);
    fireEvent.click(await screen.findByText("إظهار المزيد"));
    expect(await screen.findByText("صنف 64")).toBeTruthy();
    expect(screen.getByText("صنف 0")).toBeTruthy();
    expect(screen.queryByText("إظهار المزيد")).toBeNull();
    fireEvent.click(screen.getByText("بهارات"));
    expect(await screen.findByText("صنف 500")).toBeTruthy();
    expect(screen.queryByText("صنف 0")).toBeNull();
    expect(sent.some((r) => r.url === "/api/products/?q=&category=cat1")).toBe(true);
  });
});

describe("supplier", () => {
  it("edits name and phone from the statement", async () => {
    const supplier = { id: "x1", name: "النيل", phone: "1", payable: 0 };
    const sent = fakeServer(
      (r) => (r.url === "/api/suppliers/x1/statement/" ? reply({ supplier, rows: [] }) : undefined),
      "owner",
      ["purchase.manage"],
    );
    show(
      <Routes>
        <Route path="/suppliers/:id" element={<SupplierScreen />} />
      </Routes>,
      "/suppliers/x1",
    );
    fireEvent.click(await screen.findByText("تعديل المورد"));
    const name = screen.getByDisplayValue("النيل");
    fireEvent.change(name, { target: { value: "النيل الأزرق" } });
    fireEvent.click(screen.getByText("حفظ"));
    await waitFor(() =>
      expect(sent.find((r) => r.method === "PATCH")).toMatchObject({
        url: "/api/suppliers/x1/",
        body: { name: "النيل الأزرق", phone: "1" },
      }),
    );
  });
});

describe("customer statement", () => {
  it("warns about a repeated reference on receipt and on confirmation", async () => {
    const transfer = {
      id: "t1",
      sale_number: "SAL-000005",
      amount: 900,
      reference: "TX1",
      received_by: "",
      at: SHIFT.opened_at,
      duplicate_of: ["SAL-000002"],
    };
    const uses = [{ number: "SAL-000002", customer: "علي", amount: 900, at: SHIFT.opened_at }];
    const sent = fakeServer(
      (r) => {
        if (r.url === "/api/customers/c1/statement/")
          return reply({
            customer: CUSTOMER,
            rows: [],
            pending_transfers: [transfer],
            open_entries: [],
          });
        if (r.url === "/api/customers/c1/receipts/")
          return r.body.confirm_duplicate_reference
            ? reply({
                id: "r",
                number: "RCT-1",
                amount: 100,
                allocated: 0,
                credit: 0,
                debt_after: 0,
              })
            : reply({ error: "duplicate_reference", detail: "x", uses }, 409);
        return undefined;
      },
      "owner",
      ["bank.confirm"],
    );
    show(
      <Routes>
        <Route path="/customers/:id" element={<StatementScreen />} />
      </Routes>,
      "/customers/c1",
    );
    expect(await screen.findByText("مرجع مكرر")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("المبلغ المستلم"), { target: { value: "100" } });
    fireEvent.click(screen.getByText("بنكك"));
    fireEvent.change(screen.getByLabelText(/مرجع/), { target: { value: "TX1" } });
    fireEvent.click(screen.getByText("تسجيل السداد"));
    fireEvent.click(await screen.findByText("متابعة رغم التكرار"));
    await screen.findByText(/RCT-1/);
    fireEvent.click(screen.getByText("تأكيد التحويل"));
    expect(screen.getByText(/SAL-000002/)).toBeTruthy();
    fireEvent.click(screen.getAllByText("تأكيد التحويل").at(-1)!);
    await waitFor(() =>
      expect(sent.find((r) => r.url.endsWith("/decision/"))?.body).toEqual({
        decision: "confirmed",
        confirm_duplicate_reference: true,
      }),
    );
  });
});

describe("normalize", () => {
  it("matches the server's rules", () => {
    expect(normalize("أرُزّ")).toBe("ارز");
    expect(normalize(" قهوة ١٠٠ ")).toBe("قهوه 100");
    expect(normalize("مصطفى")).toBe(normalize("مصطفي"));
  });
});
