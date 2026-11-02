// المرحلة 7، الدفعة 1: الرسائل العابرة، زر التحميل، النافذة (التباين في tests/test_design_tokens.py).
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Button } from "../components/Button";
import { ToastProvider, useToast } from "../components/kit";
import { Dialog } from "../components/ui";

function Pusher() {
  const toast = useToast();
  return (
    <button
      type="button"
      onClick={() => toast("success", `msg-${Math.random().toString(36).slice(2, 6)}`)}
    >
      push
    </button>
  );
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Toast", () => {
  it("disappears after its time, pauses on focus, and keeps at most three", () => {
    vi.useFakeTimers();
    render(
      <ToastProvider ms={6000}>
        <Pusher />
      </ToastProvider>,
    );
    const push = screen.getByText("push");
    act(() => {
      for (let i = 0; i < 5; i++) fireEvent.click(push);
    });
    expect(document.querySelectorAll(".toast")).toHaveLength(3);
    const first = document.querySelector<HTMLElement>(".toast")!;
    act(() => first.focus());
    act(() => {
      vi.advanceTimersByTime(7000);
    });
    expect(document.querySelectorAll(".toast")).toHaveLength(1); // المركّز عليه باقٍ
    act(() => first.blur());
    act(() => {
      vi.advanceTimersByTime(6100);
    });
    expect(document.querySelectorAll(".toast")).toHaveLength(0);
  });
});

describe("Button", () => {
  it("is disabled and busy while loading, so the action cannot repeat", () => {
    const onClick = vi.fn();
    render(
      <Button loading onClick={onClick}>
        save
      </Button>,
    );
    const btn = screen.getByRole("button");
    expect(btn).toHaveProperty("disabled", true);
    expect(btn.getAttribute("aria-busy")).toBe("true");
    fireEvent.click(btn);
    expect(onClick).not.toHaveBeenCalled();
  });
});

describe("Dialog", () => {
  it("returns focus to its opener, and Escape does not close during a save", () => {
    const opener = document.createElement("button");
    document.body.appendChild(opener);
    opener.focus();
    const onClose = vi.fn();
    const { rerender, unmount } = render(
      <Dialog title="d" onClose={onClose} busy>
        <input aria-label="x" />
      </Dialog>,
    );
    expect(document.activeElement?.getAttribute("aria-label")).toBe("x");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    rerender(
      <Dialog title="d" onClose={onClose}>
        <input aria-label="x" />
      </Dialog>,
    );
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    expect(document.activeElement).toBe(opener);
    opener.remove();
  });
});
