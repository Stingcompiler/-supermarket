import { describe, expect, it } from "vitest";
import { lineTotal, plan, type Method } from "../screens/pos/cart";
import type { Product } from "../types";

const product = (price: number): Product => ({
  id: "p",
  sku: "S",
  name_ar: "x",
  unit: { code: "pc", name_ar: "عبوة" },
  sale_price: price,
  is_weighed: false,
  stock_milli: 1000,
  reorder_level_milli: 0,
  barcodes: [],
  units: [],
});

const m = (...x: Method[]) => new Set<Method>(x);

describe("cart display math", () => {
  it("rounds line totals like the server (half up)", () => {
    expect(lineTotal({ key: "a", product: product(2400), qtyMilli: 750 })).toBe(1800);
    expect(lineTotal({ key: "a", product: product(500), qtyMilli: 1 })).toBe(1);
    expect(lineTotal({ key: "a", product: product(499), qtyMilli: 1 })).toBe(0);
  });

  it("cash only: change from tendered, never a negative split", () => {
    expect(plan(9000, m("cash"), 10000, null)).toMatchObject({
      cash: 9000,
      change: 1000,
      valid: true,
    });
    expect(plan(9000, m("cash"), 5000, null).valid).toBe(false);
    expect(plan(9000, m("cash"), null, null)).toMatchObject({ cash: 9000, valid: true });
  });

  it("credit absorbs the remainder after cash and bank", () => {
    expect(plan(9000, m("cash", "bank", "credit"), 4000, 1000)).toEqual({
      cash: 4000,
      bank: 1000,
      credit: 4000,
      change: 0,
      valid: true,
    });
    expect(plan(9000, m("cash", "credit"), 10000, null).valid).toBe(false);
  });

  it("bank only takes the total", () => {
    expect(plan(3000, m("bank"), null, null)).toMatchObject({ bank: 3000, valid: true });
  });
});
