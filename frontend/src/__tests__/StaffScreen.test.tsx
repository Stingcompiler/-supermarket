// المصفوفة تُعرض من الخادم؛ غير المالك يرى القيم ولا يعدّلها.
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StaffScreen } from "../screens/StaffScreen";
import { SessionProvider } from "../session";

const MATRIX = {
  permissions: [
    { code: "sale.post", name_ar: "بيع وتحصيل", delegable: true },
    { code: "backup.restore", name_ar: "استعادة قاعدة التشغيل", delegable: false },
  ],
  roles: ["cashier", "manager", "owner", "reports", "stock"].map((code) => ({
    code,
    name_ar: code,
    grants: {
      "sale.post": code !== "reports" && code !== "stock",
      "backup.restore": code === "owner",
    },
    defaults: {
      "sale.post": code !== "reports" && code !== "stock",
      "backup.restore": code === "owner",
    },
  })),
  user_overrides: [],
};

function setup(role: string, perms: string[]) {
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
                role,
                role_label: role,
                language: "ar",
                has_pin: false,
                perms,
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

describe("StaffScreen matrix", () => {
  it("owner can edit cells; non-delegable permissions are labelled", async () => {
    setup("owner", []);
    const box = await screen.findByLabelText("بيع وتحصيل — كاشير");
    expect((box as HTMLInputElement).checked).toBe(true);
    expect((box as HTMLInputElement).disabled).toBe(false);
    expect(screen.getByText("لا تُفوَّض")).toBeTruthy();
    expect(screen.getByText("موظف جديد")).toBeTruthy();
  });

  it("manager sees the matrix read-only and cannot add staff", async () => {
    setup("manager", ["audit.view"]);
    const box = await screen.findByLabelText("بيع وتحصيل — مسؤول مخزون");
    expect((box as HTMLInputElement).checked).toBe(false);
    expect((box as HTMLInputElement).disabled).toBe(true);
    expect(screen.queryByText("موظف جديد")).toBeNull();
  });
});
