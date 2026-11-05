// N-017 (1): مربع منح صلاحية غير قابلة للتفويض لدور معطّل للمالك (الخادم يرفض المنح 422)؛
// السحب (إلغاء صلاحية افتراضية) يبقى ممكناً.
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StaffScreen } from "../screens/StaffScreen";
import { SessionProvider } from "../session";

const ROLES = ["cashier", "manager", "owner", "reports", "stock"];

const MATRIX = {
  permissions: [
    { code: "sale.post", name_ar: "بيع وتحصيل", delegable: true },
    { code: "debt.waive", name_ar: "إعفاء من دين", delegable: false },
    { code: "settings.identity", name_ar: "هوية المتجر", delegable: false },
  ],
  roles: ROLES.map((code) => {
    const grants = {
      "sale.post": code !== "reports" && code !== "stock",
      "debt.waive": code === "owner",
      "settings.identity": code === "owner" || code === "manager",
    };
    return { code, name_ar: code, grants, defaults: grants };
  }),
  user_overrides: [],
};

function setup() {
  vi.stubGlobal("fetch", (input: RequestInfo | URL) => {
    const url = String(input);
    const body =
      url === "/api/status/"
        ? {
            mode: "store",
            reader: null,
            setup_completed: true,
            store_name: "س",
            app_version: "0.1.0",
            accepting_writes: true,
          }
        : url === "/api/auth/me/"
          ? {
              user: {
                id: "u",
                username: "u",
                display_name: "م",
                role: "owner",
                role_label: "owner",
                language: "ar",
                has_pin: false,
                perms: [],
                is_active: true,
              },
            }
          : url === "/api/permissions/"
            ? MATRIX
            : url === "/api/staff/"
              ? []
              : { overdue: { customers: 0 }, last_backup: null };
    return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
  });
  render(
    <MemoryRouter>
      <SessionProvider>
        <StaffScreen />
      </SessionProvider>
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("StaffScreen non-delegable permissions", () => {
  it("disables granting a non-delegable permission to a role", async () => {
    setup();
    const waive = await screen.findByLabelText("إعفاء من دين — كاشير");
    expect((waive as HTMLInputElement).checked).toBe(false);
    expect((waive as HTMLInputElement).disabled).toBe(true);
    const sale = screen.getByLabelText("بيع وتحصيل — مسؤول مخزون");
    expect((sale as HTMLInputElement).disabled).toBe(false); // القابلة للتفويض تُمنح
  });

  it("still lets the owner revoke a non-delegable default", async () => {
    setup();
    const identity = await screen.findByLabelText("هوية المتجر — مدير");
    expect((identity as HTMLInputElement).checked).toBe(true);
    expect((identity as HTMLInputElement).disabled).toBe(false);
  });
});
