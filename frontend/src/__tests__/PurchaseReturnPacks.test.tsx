// مرتجع الشراء لبند كرتونة (صنف غير موزون، معامل 12): يُدخل بالعبوات ويُرسل base_qty_milli، فيمكن رد
// عبوة واحدة من كرتونة من الواجهة (3-U2، كما في مرتجع البيع). الموزون يبقى بوحدة الشراء (اختبار آخر).
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PurchaseEditor } from "../screens/PurchasesScreen";
import { SessionProvider } from "../session";

const created: unknown[] = [];

const sugar = {
  id: "pr1",
  sku: "S1",
  name_ar: "سكر",
  unit: { code: "pack", name_ar: "عبوة" },
  sale_price: 1500,
  is_weighed: false,
  stock_milli: 0,
  reorder_level_milli: 0,
  barcodes: [],
  units: [{ id: "ctn", code: "ctn", name_ar: "كرتونة", factor_milli: 12000, sale_price: 17000 }],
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
      return json([{ id: "s1", name: "مورد", phone: "", payable: 24000 }]);
    if (url === "/api/purchases/p1/")
      return json({
        id: "p1",
        status: "posted",
        number: "PUR-000001",
        supplier: { id: "s1", name: "مورد", phone: "", payable: 24000 },
        supplier_ref: "",
        invoice_date: "2026-11-03",
        note: "",
        total: 24000,
        lines: [
          {
            id: "pl1",
            product_id: "pr1",
            product: "سكر",
            product_unit_id: "ctn",
            unit: "كرتونة",
            qty_milli: 2000,
            unit_cost: 12000,
            total: 24000,
            unit_factor_milli: 12000,
            base_qty_milli: 24000,
            returned_base_milli: 1000, // عبوة رُدّت سابقاً: 23 باقية
          },
        ],
      });
    if (url === "/api/products/pr1/") return json(sugar);
    if (url === "/api/purchases/p1/returns/") return json([]);
    if (url === "/api/purchase-returns/" && method === "POST") {
      created.push(JSON.parse(String(init?.body)));
      return json({ id: "r1", status: "draft", total: 1000 }, 201);
    }
    if (url === "/api/purchase-returns/r1/post/")
      return json({ number: "PRT-000002", total: 1000 });
    return json({ overdue: { customers: 0 }, last_backup: null });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function openReturnDialog() {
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
  const input = (await screen.findByLabelText("الكمية المرتجعة سكر")) as HTMLInputElement;
  await waitFor(() => expect(input.placeholder).toBe("23")); // الباقي بالعبوات
  return input;
}

async function submit() {
  fireEvent.change(screen.getByLabelText("سبب المرتجع"), { target: { value: "تالف" } });
  fireEvent.click(screen.getByRole("button", { name: "إنشاء المرتجع واعتماده" }));
  await waitFor(() => expect(created.length).toBe(1));
}

describe("PurchaseReturns for a carton line", () => {
  it("enters packs and sends the base quantity", async () => {
    const input = await openReturnDialog();
    expect(input.title).toBe("الكمية بـ عبوة");
    fireEvent.change(input, { target: { value: "1" } });
    await submit();
    expect(created[0]).toEqual({
      purchase_id: "p1",
      reason: "تالف",
      lines: [{ purchase_line_id: "pl1", base_qty_milli: 1000 }],
    });
  });

  it("«all that is left» returns the remaining packs", async () => {
    await openReturnDialog();
    fireEvent.click(screen.getByRole("button", { name: "كل الباقي سكر" }));
    expect((screen.getByLabelText("الكمية المرتجعة سكر") as HTMLInputElement).value).toBe("23");
    await submit();
    expect(created[0]).toEqual({
      purchase_id: "p1",
      reason: "تالف",
      lines: [{ purchase_line_id: "pl1", base_qty_milli: 23000 }],
    });
  });
});
