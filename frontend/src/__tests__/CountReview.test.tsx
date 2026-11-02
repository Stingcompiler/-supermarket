// المرحلة 7، الدفعة 5: مراجعة الجرد قبل الاعتماد تعرض الفروق وما لم يُعد.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { CountReview } from "../screens/InventoryScreen";

afterEach(cleanup);

const line = (
  id: string,
  product: string,
  system: number,
  counted: number | null,
  reason = "count",
) => ({
  id,
  product,
  unit: "عبوة",
  system_qty_milli: system,
  counted_qty_milli: counted,
  diff_milli: counted === null ? null : counted - system,
  reason,
});

describe("CountReview", () => {
  it("lists only differences, counts uncounted lines, and shows the reason", () => {
    render(
      <CountReview
        lines={[
          line("1", "سكر", 10_000, 8_000, "damaged"),
          line("2", "عدس", 5_000, 5_000),
          line("3", "زيت", 3_000, null),
        ]}
      />,
    );
    expect(screen.getByText("سكر")).toBeTruthy();
    expect(screen.queryByText("عدس")).toBeNull(); // بلا فرق
    expect(screen.queryByText("زيت")).toBeNull(); // لم يُعد
    expect(screen.getByText(/أصناف لم تُعد/).textContent).toContain("(1)");
    expect(screen.getByText("تالف")).toBeTruthy();
    expect(screen.getByText("2 / 3")).toBeTruthy();
  });

  it("says there are no differences when the count matches", () => {
    render(<CountReview lines={[line("1", "سكر", 1_000, 1_000)]} />);
    expect(screen.getByText(/لا فروق/)).toBeTruthy();
  });
});
