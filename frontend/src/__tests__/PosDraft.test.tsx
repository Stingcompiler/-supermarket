/** السلة المحفوظة، المرجع المكرر، والرصيد المقدم في نقطة البيع. */
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PosScreen } from "../screens/pos/PosScreen";
import { CUSTOMER, fakeServer, PRODUCT, reply, SALE, show, type Sent } from "./helpers163";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const line = { product: PRODUCT, product_unit_id: null, qty_milli: 2000 };
const saved = (id: string, extra = {}) => ({
  id,
  at: "2026-12-24T10:00:00Z",
  discount: "",
  customer: null,
  lines: [line],
  ...extra,
});
const drafts = (sent: Sent[]) =>
  sent.filter((r) => r.method === "PUT" && r.url === "/api/pos/draft/");
const sales = (sent: Sent[]) => sent.filter((r) => r.method === "POST" && r.url === "/api/sales/");
const withDraft = (draft: object) => (r: Sent) =>
  r.url === "/api/pos/draft/" && r.method === "GET" ? reply(draft) : undefined;

describe("saved cart", () => {
  it("restores the unfinished invoice and the held ones, and sells under the same cart id", async () => {
    const restore = withDraft({
      cart: saved("cart-7", { discount: "100", customer: CUSTOMER }),
      held: [saved("h1")],
      dropped_lines: 1,
      completed_sale: null,
    });
    const sent = fakeServer((r) =>
      r.url === "/api/sales/" ? reply({ sale: SALE, result: {} }, 201) : restore(r),
    );
    show(<PosScreen />);
    expect(await screen.findByText(/استُرجعت فاتورة لم تكتمل/)).toBeTruthy();
    expect(screen.getByText("(1)")).toBeTruthy();
    expect(screen.getByText("أحمد")).toBeTruthy();
    fireEvent.click(screen.getByText("إتمام البيع"));
    await waitFor(() => expect(sales(sent)).toHaveLength(1));
    expect(sales(sent)[0].body).toMatchObject({ cart_id: "cart-7", discount: 100 });
    await screen.findByText(/SAL-000009/);
    // بعد النجاح لا تبقى السلة محفوظة، والمعلّقة تبقى
    await waitFor(() => expect(drafts(sent).at(-1)?.body.cart).toBeNull());
    expect(drafts(sent).at(-1)?.body.held).toHaveLength(1);
  });

  it("saves changes shortly after they happen, and at once when leaving the screen", async () => {
    const sent = fakeServer(() => undefined);
    const view = show(<PosScreen />);
    const tile = await screen.findByText("أرز");
    await waitFor(() => expect(sent.some((r) => r.url === "/api/pos/draft/")).toBe(true));
    await new Promise((r) => setTimeout(r, 20));
    expect(drafts(sent)).toHaveLength(0); // لا كتابة بلا تغيير
    fireEvent.click(tile);
    await waitFor(() => expect(drafts(sent)).toHaveLength(1));
    expect(drafts(sent)[0].body).toMatchObject({
      cart: { lines: [{ product_id: "p1", qty_milli: 1000 }] },
    });
    fireEvent.click(screen.getByLabelText("+"));
    view.unmount();
    await waitFor(() => expect(drafts(sent)).toHaveLength(2));
    expect(drafts(sent)[1].body).toMatchObject({ cart: { lines: [{ qty_milli: 2000 }] } });
  });

  it("never overwrites a draft it could not read", async () => {
    const sent = fakeServer((r) =>
      r.url === "/api/pos/draft/" && r.method === "GET" ? reply({ detail: "x" }, 500) : undefined,
    );
    show(<PosScreen />);
    fireEvent.click(await screen.findByText("أرز"));
    await new Promise((r) => setTimeout(r, 500));
    expect(drafts(sent)).toHaveLength(0);
  });

  it("says which invoice was completed instead of restoring it, once", async () => {
    const sent = fakeServer(
      withDraft({ cart: null, held: [], dropped_lines: 0, completed_sale: "SAL-000042" }),
    );
    show(<PosScreen />);
    expect(await screen.findByText(/SAL-000042/)).toBeTruthy();
    await waitFor(() => expect(drafts(sent)).toHaveLength(1)); // يُمسح عند الخادم
    expect(drafts(sent)[0].body).toEqual({ cart: null, held: [] });
  });
});

describe("payment", () => {
  it("asks before reusing a bank reference, then sends the confirmation and the receiver", async () => {
    const restore = withDraft({ cart: saved("c", { customer: CUSTOMER }), held: [] });
    const uses = [{ number: "SAL-000003", customer: "علي", amount: 900, at: SALE.posted_at }];
    const sent = fakeServer((r) => {
      if (r.url !== "/api/sales/") return restore(r);
      return r.body.confirm_duplicate_reference
        ? reply({ sale: SALE, result: {} }, 201)
        : reply({ error: "duplicate_reference", detail: "x", uses }, 409);
    });
    show(<PosScreen />);
    await screen.findByText(/استُرجعت فاتورة/);
    fireEvent.click(screen.getByText("بنكك"));
    fireEvent.click(screen.getByText("نقدي"));
    fireEvent.change(screen.getByLabelText(/مرجع/), { target: { value: "TX1" } });
    fireEvent.change(screen.getByLabelText("المستلم"), { target: { value: "هاجر" } });
    fireEvent.click(screen.getByText("إتمام البيع"));
    expect(await screen.findByText("SAL-000003")).toBeTruthy();
    expect(sales(sent)).toHaveLength(1); // لا متابعة تلقائية
    fireEvent.click(screen.getByText("متابعة رغم التكرار"));
    await screen.findByText(/SAL-000009/);
    expect(sales(sent)[1].body).toMatchObject({
      confirm_duplicate_reference: true,
      payments: [{ method: "bank", reference: "TX1", received_by: "هاجر" }],
    });
  });

  it("asks again when another invoice is resumed with the same reference still typed", async () => {
    const restore = withDraft({
      cart: saved("c", { customer: CUSTOMER }),
      held: [saved("h1", { customer: CUSTOMER })],
    });
    const uses = [{ number: "SAL-000003", customer: "علي", amount: 900, at: SALE.posted_at }];
    const sent = fakeServer((r) => {
      if (r.url !== "/api/sales/") return restore(r);
      return r.body.confirm_duplicate_reference
        ? reply({ error: "rejected", detail: "رفض آخر" }, 422)
        : reply({ error: "duplicate_reference", detail: "x", uses }, 409);
    });
    show(<PosScreen />);
    await screen.findByText(/استُرجعت فاتورة/);
    fireEvent.click(screen.getByText("بنكك"));
    fireEvent.click(screen.getByText("نقدي"));
    fireEvent.change(screen.getByLabelText(/مرجع/), { target: { value: "TX1" } });
    fireEvent.click(screen.getByText("إتمام البيع"));
    fireEvent.click(await screen.findByText("متابعة رغم التكرار"));
    await screen.findByText(/رفض آخر/);
    fireEvent.click(screen.getByText("(1)"));
    fireEvent.click(await screen.findByText("استئناف"));
    if (!screen.queryByDisplayValue("TX1")) {
      fireEvent.change(screen.getByLabelText(/مرجع/), { target: { value: "TX1" } });
    }
    fireEvent.click(screen.getByText("إتمام البيع"));
    await waitFor(() => expect(sales(sent)).toHaveLength(3));
    expect(sales(sent)[2].body).toMatchObject({
      cart_id: "h1",
      confirm_duplicate_reference: false,
    });
  });

  it("really sends the customer's advance credit with a credit sale", async () => {
    const rich = { ...CUSTOMER, credit: 500 };
    const restore = withDraft({ cart: saved("c", { customer: rich }), held: [] });
    const sent = fakeServer((r) =>
      r.url === "/api/sales/" ? reply({ sale: SALE, result: {} }, 201) : restore(r),
    );
    show(<PosScreen />);
    await screen.findByText(/استُرجعت فاتورة/);
    const box = () => screen.getByLabelText(/استخدام الرصيد المقدم/) as HTMLInputElement;
    expect(box().disabled).toBe(true); // نقدي: لا دين يُسدَّد
    fireEvent.click(screen.getByText("آجل"));
    fireEvent.click(screen.getByText("نقدي"));
    expect(box().checked).toBe(true);
    expect(screen.getByText("2,500")).toBeTruthy(); // 3000 ناقص الرصيد 500
    fireEvent.click(screen.getByText("إتمام البيع"));
    await waitFor(() => expect(sales(sent)).toHaveLength(1));
    expect(sales(sent)[0].body).toMatchObject({ use_credit: true });
  });
});
