// تنبيه مستمر لا يكرر صوته: الواجهة تمرر مؤشر الإعلان، والصوت يُشغَّل مرة لكل إعلان جديد.
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AlertProvider, playSound, useAlerts } from "../alerts";
import { SessionProvider } from "../session";

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }));
}

const played: string[] = [];
const feedUrls: string[] = [];
let announceOnce = true;

class FakeAudio {
  volume = 1;
  constructor(public src: string) {}
  play() {
    played.push(this.src);
    return this.src.includes("broken") ? Promise.reject(new Error("x")) : Promise.resolve();
  }
}

function Probe() {
  const { unread, refresh } = useAlerts();
  return (
    <button type="button" onClick={() => void refresh()}>
      unread:{unread}
    </button>
  );
}

beforeEach(() => {
  played.length = 0;
  feedUrls.length = 0;
  announceOnce = true;
  vi.stubGlobal("Audio", FakeAudio);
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
      });
    if (url === "/api/auth/me/")
      return json({
        user: {
          id: "u1",
          username: "m",
          display_name: "المدير",
          role: "manager",
          role_label: "مدير",
          language: "ar",
          has_pin: true,
        },
      });
    if (url.startsWith("/api/alerts/feed/")) {
      feedUrls.push(url);
      const first = !url.includes("after=");
      const announce =
        !first && announceOnce
          ? {
              count: 2,
              level: "follow_up",
              title: "سكر",
              sound: { level: "follow_up", url: "/api/sounds/builtin/follow_up/", volume: 50 },
            }
          : null;
      if (announce) announceOnce = false;
      return json({
        reader: false,
        cursor: first ? 3 : 5,
        announce,
        active: 2,
        unread: 2,
        blocking: [],
      });
    }
    return json({});
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("AlertProvider", () => {
  it("plays once for new alerts and passes the cursor so a persistent alert stays silent", async () => {
    render(
      <SessionProvider>
        <AlertProvider>
          <Probe />
        </AlertProvider>
      </SessionProvider>,
    );
    const btn = await screen.findByText("unread:2");
    expect(played).toEqual([]); // أول استطلاع يضبط المؤشر فقط
    for (let i = 0; i < 5; i++) {
      await act(async () => btn.click());
    }
    expect(feedUrls[0]).toBe("/api/alerts/feed/");
    expect(feedUrls[1]).toBe("/api/alerts/feed/?after=3");
    expect(feedUrls.at(-1)).toBe("/api/alerts/feed/?after=5");
    expect(played).toEqual(["/api/sounds/builtin/follow_up/"]);
  });

  it("falls back to the built-in sound when a custom sound fails", async () => {
    playSound({ level: "info", url: "/api/sounds/broken/file/", volume: 80 });
    await act(async () => undefined);
    expect(played).toEqual(["/api/sounds/broken/file/", "/api/sounds/builtin/info/"]);
  });
});
