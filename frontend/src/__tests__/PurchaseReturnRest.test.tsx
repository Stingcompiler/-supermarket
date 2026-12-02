// مرتجع الشراء: «كل الباقي» يرسل ما بقي من البند بالوحدة الأساسية كما هو، فتُرد غرامات التقريب الباقية
// من موزون معامله ليس من مضاعفات 1000 (شوال 777 غ: 3 غ لا تُكتب بوحدة الشراء) — قرار المالك 3-AB1.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PurchaseEditor } from "../screens/PurchasesScreen";
import { SessionProvider } from "../session";

const created: unknown[] = [];

const product = {
  id: "pr1",
  sku: "L1",
  name_ar: "عدس",
  unit: { code: "g", name_ar: "جرام" },
  sale_price: 9,
  is_weighed: true,
  stock_milli: 0,
  reorder_level_milli: 0,
  barcodes: [],
  units: [{ id: "u777", code: "b777", name_ar: "شوال", factor_milli: 777, sale_price: 9 }],
};

beforeEach(() => {
  created.length = 0;
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const json = (b: unknown, status = 200) =>
      Promise.resolve(new Response(JSON.stringify(b), { status }));
    if (url === "/api/status/")
      return json({
        mode: "store",
        reader: null,
        setup_completed: true,
        store_name: "س",
        app_version: "0.1.1",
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
          perms: ["purchase.manage"],
          is_active: true,
        },
      });
    if (url === "/api/suppliers/")
      return json([{ id: "s1", name: "مورد", phone: "", payable: 46 }]);
    if (url === "/api/purchases/p1/")
      return json({
        id: "p1",
        status: "posted",
        number: "PUR-000001",
        supplier: { id: "s1", name: "مورد", phone: "", payable: 46 },
        supplier_ref: "",
        invoice_date: "2026-11-03",
        note: "",
        total: 36000,
        lines: [
          {
            id: "pl1",
            product_id: "pr1",
            product: "عدس",
            product_unit_id: "u777",
            unit: "شوال",
            qty_milli: 3000,
            unit_cost: 12000,
            total: 36000,
            unit_factor_milli: 777,
            base_qty_milli: 2331,
            returned_base_milli: 2328, // ستة أنصاف شوال: 3 غ باقية
          },
        ],
      });
    if (url === "/api/products/pr1/") return json(product);
    if (url === "/api/purchases/p1/returns/") return json([]);
    if (url === "/api/purchase-returns/" && method === "POST") {
      created.push(JSON.parse(String(init?.body)));
      return json({ id: "r1", status: "draft", total: 46 }, 201);
    }
    if (url === "/api/purchase-returns/r1/post/") return json({ number: "PRT-000001", total: 46 });
    return json({ overdue: { customers: 0 }, last_backup: null });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("PurchaseReturns «all that is left»", () => {
  it("sends the remaining base quantity, not a rounded purchase-unit amount", async () => {
    render(
      <MemoryRouter initialEntries={["/purchases/p1"]}>
        <SessionProvider>
          <Routes>
            <Route path="/purchases/:id" element={<PurchaseEditor />} />
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "مرتجع شراء" }));
    const rest = await screen.findByRole("button", { name: "كل الباقي عدس" });
    await waitFor(() => expect((rest as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(rest);
    const input = screen.getByLabelText("الكمية المرتجعة عدس") as HTMLInputElement;
    expect(input.value).toBe("0.003"); // 3 غ ≈ 0.003 شوال للعرض فقط
    fireEvent.change(screen.getByLabelText("سبب المرتجع"), { target: { value: "تالف" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء المرتجع واعتماده" }));
    await waitFor(() => expect(created.length).toBe(1));
    expect(created[0]).toEqual({
      purchase_id: "p1",
      reason: "تالف",
      lines: [{ purchase_line_id: "pl1", base_qty_milli: 3 }],
    });
  });

  it("typing a quantity after choosing «all that is left» sends purchase units again", async () => {
    render(
      <MemoryRouter initialEntries={["/purchases/p1"]}>
        <SessionProvider>
          <Routes>
            <Route path="/purchases/:id" element={<PurchaseEditor />} />
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "مرتجع شراء" }));
    const rest = await screen.findByRole("button", { name: "كل الباقي عدس" });
    await waitFor(() => expect((rest as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(rest);
    fireEvent.change(screen.getByLabelText("الكمية المرتجعة عدس"), { target: { value: "0.002" } });
    fireEvent.change(screen.getByLabelText("سبب المرتجع"), { target: { value: "تالف" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء المرتجع واعتماده" }));
    await waitFor(() => expect(created.length).toBe(1));
    expect(created[0]).toEqual({
      purchase_id: "p1",
      reason: "تالف",
      lines: [{ purchase_line_id: "pl1", qty_milli: 2 }],
    });
  });
});
