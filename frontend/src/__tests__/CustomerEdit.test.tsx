// تعديل العميل من كشف حسابه: المالك يفعّل الآجل ويرفع السقف، والمدير يعدّل البيانات فقط.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { StatementScreen } from "../screens/StatementScreen";
import { SessionProvider } from "../session";

const CUSTOMER = {
  id: "c1",
  name: "أحمد",
  phone: "0912",
  area: "",
  credit_allowed: false,
  credit_limit: 0,
  credit_days: 30,
  credit_suspended: false,
  receivable: 0,
  credit: 0,
  pending_bank: 0,
  overdue: 0,
};
let me: Record<string, unknown>;
let sent: Record<string, unknown>[];

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }));

beforeEach(() => {
  sent = [];
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (init?.method === "PATCH") {
      sent.push({ url, ...JSON.parse(String(init.body)) });
      return json(CUSTOMER);
    }
    if (url === "/api/status/") return json({ mode: "store", setup_completed: true });
    if (url === "/api/auth/me/") return json({ user: me });
    if (url.endsWith("/statement/"))
      return json({ customer: CUSTOMER, rows: [], pending_transfers: [], open_entries: [] });
    return json({});
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(role: string, perms: string[]) {
  me = { id: "u1", display_name: "س", role, perms, language: "ar" };
  render(
    <MemoryRouter initialEntries={["/customers/c1"]}>
      <SessionProvider>
        <Routes>
          <Route path="/customers/:id" element={<StatementScreen />} />
        </Routes>
      </SessionProvider>
    </MemoryRouter>,
  );
}

it("lets the owner enable credit and set the limit, sending only what changed", async () => {
  open("owner", ["customer.credit"]);
  fireEvent.click(await screen.findByText("تعديل العميل"));
  fireEvent.click(screen.getByLabelText("تفعيل الآجل"));
  fireEvent.change(screen.getByLabelText("سقف الدين (جنيه)"), { target: { value: "50000" } });
  fireEvent.click(screen.getByText("حفظ"));
  await waitFor(() => expect(sent.length).toBe(1));
  expect(sent[0]).toEqual({
    url: "/api/customers/c1/",
    credit_allowed: true,
    credit_limit: 50000,
    confirm_similar: false,
  });
  expect(await screen.findByText("حُفظت بيانات العميل")).toBeTruthy();
});

it("lets a manager edit the phone without the credit fields", async () => {
  open("manager", []);
  fireEvent.click(await screen.findByText("تعديل العميل"));
  expect(screen.queryByLabelText("تفعيل الآجل")).toBeNull();
  fireEvent.change(screen.getByLabelText("الهاتف"), { target: { value: "0999" } });
  fireEvent.click(screen.getByText("حفظ"));
  await waitFor(() => expect(sent.length).toBe(1));
  expect(sent[0]).toEqual({ url: "/api/customers/c1/", phone: "0999", confirm_similar: false });
});

it("hides editing from the cashier", async () => {
  open("cashier", ["sale.post", "customer.create"]);
  await waitFor(() => expect(document.querySelector(".metrics")).toBeTruthy());
  expect(screen.queryByText("تعديل العميل")).toBeNull();
});
