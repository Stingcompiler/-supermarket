/** المظهر يُطبَّق قبل الرسم: كشفه أول فحص آلي على GitHub (كان يومض فاتحاً لمن اختار الداكن). */
import { cleanup, screen } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { useSession } from "../session";
import { fakeServer, reply, show } from "./helpers163";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("applies the user's theme before any passive effect runs", async () => {
  const seen: (string | undefined)[] = [];
  function Probe() {
    const { user } = useSession();
    // أثر الابن يسبق أثر الأب: إن كان المظهر في useEffect رأى هنا القيمة القديمة
    useEffect(() => {
      if (user) seen.push(document.documentElement.dataset.theme);
    }, [user]);
    return <span>{user?.display_name}</span>;
  }
  fakeServer((r) =>
    r.url === "/api/auth/me/"
      ? reply({ user: { id: "u1", display_name: "علي", role: "manager", theme: "dark" } })
      : undefined,
  );
  show(<Probe />);
  await screen.findByText("علي");
  await vi.waitFor(() => expect(seen).toHaveLength(1));
  expect(seen[0]).toBe("dark");
});
