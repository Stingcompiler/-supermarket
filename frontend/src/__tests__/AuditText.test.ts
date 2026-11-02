// سجل العمليات بلغة مقروءة: أسماء الإجراءات، قيم موسومة ومنسّقة، ولا معرّفات داخلية.
import { describe, expect, it } from "vitest";
import { actionLabel, detailPairs } from "../auditText";
import { setLang } from "../i18n";

describe("audit text", () => {
  it("labels actions and falls back to the code", () => {
    setLang("ar");
    expect(actionLabel("sale.post")).toBe("بيع");
    expect(actionLabel("something.new")).toBe("something.new");
    setLang("en");
    expect(actionLabel("shift.close")).toBe("Shift closed");
    setLang("ar");
  });

  it("formats money, quantities, percentages and hides internal ids", () => {
    setLang("ar");
    const pairs = detailPairs({
      number: "SAL-000002",
      total: 13500,
      qty_milli: 2750,
      discount_permille: 66,
      discount_approved_by: "019a2b3c-4d5e-7f60-8a9b-0c1d2e3f4a5b",
      customer_id: "019a2b3c-4d5e-7f60-8a9b-0c1d2e3f4a5b",
      muted: true,
      note: "",
    });
    expect(pairs).toEqual([
      ["الرقم", "SAL-000002"],
      ["الإجمالي", "13,500"],
      ["الكمية", "2.75"],
      ["نسبة الخصم", "6.6%"],
      ["مكتوم", "نعم"],
    ]);
  });
});
