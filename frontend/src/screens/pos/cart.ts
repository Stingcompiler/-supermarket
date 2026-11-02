/** حسابات عرض السلة والدفع. للعرض فقط: الخادم هو من يعتمد الإجمالي والتقسيم. */
import type { Product } from "../../types";

export interface CartUnit {
  id: string;
  name_ar: string;
  factor_milli: number;
  sale_price: number;
}

export interface CartLine {
  key: string;
  product: Product;
  qtyMilli: number; // بوحدة البيع المختارة (الأساسية إن لم تُحدد)
  unit?: CartUnit;
}

export function unitPrice(l: CartLine): number {
  return l.unit ? l.unit.sale_price : l.product.sale_price;
}

export function unitName(l: CartLine): string {
  return l.unit ? l.unit.name_ar : l.product.unit.name_ar;
}

export type Method = "cash" | "bank" | "credit";

export function lineTotal(l: CartLine): number {
  // نفس قاعدة الخادم: الكمية × السعر بالألف، تقريب نصف الجنيه لأعلى
  return Math.floor((l.qtyMilli * unitPrice(l) + 500) / 1000);
}

export function cartTotal(lines: CartLine[]): number {
  return lines.reduce((s, l) => s + lineTotal(l), 0);
}

export interface PaymentPlan {
  cash: number;
  bank: number;
  credit: number;
  change: number;
  valid: boolean;
}

/**
 * الوسيلة التي «تمتص الباقي»: الآجل إن اختير، وإلا النقد، وإلا التحويل.
 * المبالغ الأخرى يُدخلها الكاشير.
 */
export function plan(
  total: number,
  methods: Set<Method>,
  cashGiven: number | null,
  bankGiven: number | null,
): PaymentPlan {
  const remainder: Method = methods.has("credit")
    ? "credit"
    : methods.has("cash")
      ? "cash"
      : "bank";
  let cash = 0;
  let bank = 0;
  let credit = 0;
  let change = 0;
  if (methods.has("bank") && remainder !== "bank") bank = bankGiven ?? 0;
  if (methods.has("cash") && remainder !== "cash") cash = cashGiven ?? 0;
  const left = total - cash - bank;
  if (remainder === "credit") credit = left;
  else if (remainder === "cash") {
    cash = left;
    if (cashGiven !== null && cashGiven > left) change = cashGiven - left;
  } else bank = left;
  const valid =
    methods.size > 0 &&
    cash >= 0 &&
    bank >= 0 &&
    credit >= 0 &&
    cash + bank + credit === total &&
    (remainder !== "cash" || cashGiven === null || cashGiven >= left);
  return { cash, bank, credit, change, valid };
}
