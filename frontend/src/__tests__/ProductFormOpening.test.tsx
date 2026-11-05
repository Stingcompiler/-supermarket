// نموذج الصنف: حقلا الرصيد الافتتاحي وتكلفته لمن يملك purchase.manage فقط، ولا يُرسلان لغيره (D-121).
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProductForm } from "../screens/ProductForm";
import { SessionProvider } from "../session";

const bodies: Record<string, unknown>[] = [];

function stub(perms: string[], role = "manager") {
  bodies.length = 0;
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
          role,
          role_label: role,
          language: "ar",
          has_pin: true,
          perms,
          is_active: true,
        },
      });
    if (url === "/api/products/" && init?.method === "POST") {
      bodies.push(JSON.parse(String(init.body)));
      return json({ id: "p", name_ar: "شاي" }, 201);
    }
    return json({});
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function mount() {
  render(
    <MemoryRouter>
      <SessionProvider>
        <ProductForm onClose={() => undefined} onSaved={() => undefined} />
      </SessionProvider>
    </MemoryRouter>,
  );
}

describe("ProductForm opening stock", () => {
  it("hides opening quantity and cost without purchase.manage and sends zeros", async () => {
    stub(["catalog.manage"]);
    mount();
    fireEvent.change(await screen.findByLabelText("اسم الصنف"), { target: { value: "شاي" } });
    fireEvent.change(screen.getByLabelText(/الكود/), { target: { value: "TEA" } });
    fireEvent.change(screen.getByLabelText(/سعر البيع/), { target: { value: "900" } });
    expect(screen.queryByLabelText("الكمية الافتتاحية")).toBeNull();
    expect(screen.queryByLabelText("تكلفة الوحدة (جنيه)")).toBeNull();
    fireEvent.click(screen.getByText("حفظ"));
    await vi.waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].opening_qty_milli).toBe(0);
    expect(bodies[0].opening_cost_milli).toBe(0);
  });

  it("shows them to a user with purchase.manage", async () => {
    stub(["catalog.manage", "purchase.manage"]);
    mount();
    expect(await screen.findByLabelText("الكمية الافتتاحية")).toBeTruthy();
    expect(screen.getByLabelText("تكلفة الوحدة (جنيه)")).toBeTruthy();
  });
});
