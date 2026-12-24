// صنف خارج الدفعة المحمّلة (أول 60) يُعثر عليه بالاسم وبالكود ويُضاف إلى السلة.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { PosScreen } from "../screens/pos/PosScreen";
import { SessionProvider } from "../session";

const product = (id: string, sku: string, name_ar: string) => ({
  id,
  sku,
  name_ar,
  unit: { code: "pc", name_ar: "عبوة" },
  sale_price: 1500,
  is_weighed: false,
  stock_milli: 20000,
  reorder_level_milli: 0,
  barcodes: [],
  units: [],
});
const LOADED = product("p1", "SUG", "سكر");
const FAR = product("p99", "ANIS", "يانسون");

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }));

const fakeFetch = vi.fn((input: RequestInfo | URL) => {
  const url = decodeURIComponent(String(input));
  if (url === "/api/status/") return json({ mode: "store", setup_completed: true });
  if (url === "/api/auth/me/")
    return json({ user: { id: "u1", display_name: "الكاشير", role: "cashier", language: "ar" } });
  if (url === "/api/shift/current/")
    return json({ shift: { id: "s1", number: "SHF-1", opened_at: "2026-11-02T08:00:00Z" } });
  if (url === "/api/products/") return json([LOADED]);
  if (url === "/api/products/?q=يانس" || url === "/api/products/?q=anis") return json([FAR]);
  if (url.startsWith("/api/products/?q=")) return json([]);
  if (url.startsWith("/api/products/barcode/")) return json({ error: "not_found" }, 404);
  return json({});
});

async function flush(ms = 20) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(async () => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", fakeFetch);
  render(
    <MemoryRouter>
      <SessionProvider>
        <PosScreen />
      </SessionProvider>
    </MemoryRouter>,
  );
  await flush();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const type = (value: string) =>
  fireEvent.change(screen.getByRole("textbox", { name: /بحث|باركود/ }), { target: { value } });

it("shows a product that was not in the loaded page and sells it", async () => {
  expect(screen.queryByText("يانسون")).toBeNull();
  type("يانس");
  await flush(300);
  fireEvent.click(screen.getByText("يانسون"));
  await flush();
  expect(document.querySelector(".cart-line")?.textContent).toContain("يانسون");
});

it("adds it by its code with Enter, and still reports an unknown code", async () => {
  type("anis");
  fireEvent.keyDown(screen.getByRole("textbox", { name: /بحث|باركود/ }), { key: "Enter" });
  await flush();
  expect(document.querySelector(".cart-line")?.textContent).toContain("يانسون");
  type("nope");
  fireEvent.keyDown(screen.getByRole("textbox", { name: /بحث|باركود/ }), { key: "Enter" });
  await flush();
  expect(screen.getByText("لم يُعثر على صنف بهذا الباركود")).toBeTruthy();
});
