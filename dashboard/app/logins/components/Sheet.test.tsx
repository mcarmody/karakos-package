// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import Sheet from "./Sheet";

// The Sheet's focus effect must not re-run when a parent passes a new onClose each render:
// a re-run moved focus off a textarea inside the sheet on every keystroke, which closed the keyboard.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

function sheet(onClose: () => void) {
  return (
    <Sheet open onClose={onClose} label="Write an answer">
      <textarea defaultValue="" aria-label="Your answer" />
    </Sheet>
  );
}

describe("Sheet focus", () => {
  it("keeps focus in a textarea when the parent re-renders with a new onClose", () => {
    act(() => root.render(sheet(() => {})));
    const textarea = document.body.querySelector("textarea")!;
    act(() => textarea.focus());
    expect(document.activeElement).toBe(textarea);

    // Each keystroke re-renders the parent with a fresh arrow function.
    for (let i = 0; i < 3; i++) {
      act(() => root.render(sheet(() => {})));
      expect(document.activeElement).toBe(textarea);
    }
  });

  it("calls the latest onClose on Escape, not the one from the first render", () => {
    const first = vi.fn();
    const latest = vi.fn();
    act(() => root.render(sheet(first)));
    act(() => root.render(sheet(latest)));
    act(() => {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    });
    expect(latest).toHaveBeenCalledTimes(1);
    expect(first).not.toHaveBeenCalled();
  });

  it("still takes focus when it opens", () => {
    act(() => root.render(sheet(() => {})));
    expect(document.activeElement).toBe(document.body.querySelector('[role="dialog"]'));
  });
});
