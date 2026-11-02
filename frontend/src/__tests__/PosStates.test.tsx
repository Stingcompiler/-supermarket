// المرحلة 7، الدفعة 2: اعتماد المشرف يشترط السبب، وحوار الموزون يحسب الوزن من المبلغ.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SupervisorApproval, WeighDialog } from "../screens/pos/PosScreen";
import type { Product } from "../types";

beforeEach(() => {
  vi.stubGlobal("fetch", () =>
    Promise.resolve(
      new Response(JSON.stringify([{ username: "mgr", display_name: "المدير", role: "manager" }]), {
        status: 200,
      }),
    ),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SupervisorApproval", () => {
  it("needs both PIN and a reason, and sends the reason", async () => {
    const onApprove = vi.fn();
    render(
      <SupervisorApproval
        reason="credit"
        onClose={() => undefined}
        onApprove={onApprove}
        busy={false}
        error={null}
      />,
    );
    await screen.findByText("المدير");
    const approve = screen.getByRole("button", { name: /اعتماد|موافقة/ });
    fireEvent.change(screen.getByLabelText(/الرقم السري|PIN/), { target: { value: "2222" } });
    expect(approve).toHaveProperty("disabled", true);
    fireEvent.change(screen.getByLabelText(/سبب الاعتماد/), { target: { value: "عميل دائم" } });
    expect(approve).toHaveProperty("disabled", false);
    fireEvent.click(approve);
    expect(onApprove).toHaveBeenCalledWith({ username: "mgr", pin: "2222", reason: "عميل دائم" });
  });
});

describe("WeighDialog", () => {
  const lentils = {
    id: "p1",
    sku: "LEN",
    name_ar: "عدس",
    unit: { code: "kg", name_ar: "كجم" },
    sale_price: 2400,
    is_weighed: true,
    stock_milli: 10_000,
    reorder_level_milli: 0,
    barcodes: [],
    units: [],
  } as Product;

  it("computes the weight from an amount and adds that weight", () => {
    const onAdd = vi.fn();
    render(<WeighDialog product={lentils} onClose={() => undefined} onAdd={onAdd} />);
    const fields = screen.getAllByRole("textbox");
    fireEvent.change(fields[1], { target: { value: "1200" } }); // مبلغ
    expect(screen.getByText("0.5")).toBeTruthy(); // نصف كيلو
    fireEvent.click(screen.getByRole("button", { name: /إضافة/ }));
    expect(onAdd).toHaveBeenCalledWith(500);
  });
});
