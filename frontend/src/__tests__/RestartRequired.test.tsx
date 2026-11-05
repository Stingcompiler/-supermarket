// N-025 (5-V1): بعد رجوع ناقص يرد الخادم 503 restart_required لكل طلب API؛ الواجهة تغطي الشاشة برسالة
// «أعد التشغيل» بدل رسالة خطأ عامة، والاستعادة الجارية لحظياً لا تغطيها.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConnectionGuard } from "../components/ConnectionGuard";
import { get } from "../http";

function stub503(error: string) {
  vi.stubGlobal("fetch", () =>
    Promise.resolve(new Response(JSON.stringify({ error, detail: "x" }), { status: 503 })),
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("restart required", () => {
  it("covers the screen when the server asks for a restart", async () => {
    stub503("restart_required");
    render(
      <ConnectionGuard>
        <p>child</p>
      </ConnectionGuard>,
    );
    expect(screen.getByText("child")).toBeTruthy();
    await get("/api/status/").catch(() => undefined);
    expect(await screen.findByText("أعد تشغيل التطبيق")).toBeTruthy();
    expect(screen.queryByText("child")).toBeNull();
  });

  it("does not cover the screen for a restore in progress", async () => {
    stub503("restore_in_progress");
    render(
      <ConnectionGuard>
        <p>child</p>
      </ConnectionGuard>,
    );
    await get("/api/status/").catch(() => undefined);
    expect(screen.getByText("child")).toBeTruthy();
    expect(screen.queryByText("أعد تشغيل التطبيق")).toBeNull();
  });
});
