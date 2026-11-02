// المرحلة 7، الدفعة 6: قص صورة الهوية (رياضيات القص) وقائمة الجرس المنسدلة.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AlertsMenu } from "../components/AlertsMenu";
import { cropRect } from "../components/ImageCropper";
import { SessionProvider } from "../session";

describe("cropRect", () => {
  it("covers the frame at the requested aspect, centred by default", () => {
    const r = cropRect(3000, 2000, 3, 1, 0, 0); // صورة 3:2 إلى 3:1
    expect(r.sw).toBe(3000);
    expect(r.sh).toBe(1000);
    expect(r.sx).toBe(0);
    expect(r.sy).toBe(500);
  });
  it("zooms in and stays inside the image at the extremes", () => {
    const r = cropRect(1000, 1000, 1, 2, 1, -1);
    expect(r.sw).toBe(500);
    expect(r.sx + r.sw).toBe(1000); // أقصى اليمين
    expect(r.sy).toBe(0); // أعلى
    const clamped = cropRect(1000, 1000, 1, 0.5, 5, 5); // zoom<1 وإزاحة خارج المدى
    expect(clamped.sw).toBe(1000);
    expect(clamped.sx).toBe(0);
  });
});

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }));
}

beforeEach(() => {
  vi.stubGlobal("fetch", (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/api/status/")
      return json({ mode: "store", reader: null, setup_completed: true, store_name: "س" });
    if (url === "/api/auth/me/") return json({ detail: "x" }, 403);
    if (url.startsWith("/api/alerts/?status=active"))
      return json({
        reader: false,
        items: [
          {
            id: "a1",
            rule: "low_stock",
            rule_name: "انخفاض المخزون",
            level: "follow_up",
            title: "سكر",
            detail: { qty_milli: 2000, reorder_level_milli: 5000, unit: "عبوة", product_id: "p1" },
            subject_id: "p1",
            active: true,
            read: false,
            from_backup: false,
          },
        ],
      });
    return json({});
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("AlertsMenu", () => {
  it("opens a list of active alerts from the bell and closes with Escape", async () => {
    render(
      <MemoryRouter>
        <SessionProvider>
          <AlertsMenu />
        </SessionProvider>
      </MemoryRouter>,
    );
    const bell = screen.getByRole("button", { expanded: false });
    fireEvent.click(bell);
    expect(await screen.findByText("انخفاض المخزون")).toBeTruthy();
    expect(screen.getByText("متابعة")).toBeTruthy();
    expect(screen.getByText("عرض كل التنبيهات")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByText("انخفاض المخزون")).toBeNull();
  });
});
