// بوابة المرحلة 6: تبديل اللغة يقلب الاتجاه ويبدّل النصوص، والمظهر يُطبَّق من تفضيل الموظف.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { t } from "../i18n";
import { SessionProvider } from "../session";

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }));
}

function stub(user: Record<string, unknown> | null, storeLanguage = "ar") {
  vi.stubGlobal("fetch", (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/api/status/")
      return json({
        mode: "store",
        reader: null,
        setup_completed: true,
        store_name: "بقالة",
        app_version: "0.1.0",
        accepting_writes: true,
        language: storeLanguage,
      });
    if (url === "/api/auth/me/") return user ? json({ user }) : json({ detail: "x" }, 403);
    return json({});
  });
}

const base = {
  id: "u1",
  username: "m",
  display_name: "Ali",
  role: "manager",
  role_label: "مدير",
  has_pin: true,
  perms: [],
  is_active: true,
};

function Probe() {
  return <span>{t("nav.reports")}</span>;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("language and theme", () => {
  it("English user: LTR, English strings, dark theme", async () => {
    stub({ ...base, language: "en", theme: "dark" });
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    expect(await screen.findByText("Reports")).toBeTruthy();
    expect(document.documentElement.dir).toBe("ltr");
    expect(document.documentElement.lang).toBe("en");
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("Arabic user: RTL, Arabic strings, light theme", async () => {
    stub({ ...base, language: "ar", theme: "light" });
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    expect(await screen.findByText("التقارير")).toBeTruthy();
    expect(document.documentElement.dir).toBe("rtl");
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  it("login screen follows the store default language", async () => {
    stub(null, "en");
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    expect(await screen.findByText("Reports")).toBeTruthy();
    expect(document.documentElement.dir).toBe("ltr");
  });
});
