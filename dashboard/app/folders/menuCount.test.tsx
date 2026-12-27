// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { readFileSync } from "fs";
import { join } from "path";
import { announceWaitingFolders, useWaitingFolders } from "@/app/components/useFolderNav";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

afterEach(() => vi.unstubAllGlobals());

function Count() {
  return <i>{useWaitingFolders(true)}</i>;
}

describe("Shared folders, around the page", () => {
  it("the number in the menu follows the page at once", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ requests: [{}] }), { status: 200 })));
    const host = document.createElement("div");
    const root = createRoot(host);
    await act(async () => root.render(<Count />));
    expect(host.textContent).toBe("1");
    act(() => announceWaitingFolders(0));
    expect(host.textContent).toBe("0");
    act(() => root.unmount());
  });

  it("the shade behind the sheet is not held to the width of the text", () => {
    const css = readFileSync(join(__dirname, "folders.css"), "utf-8");
    expect(css).toMatch(/\.folders-page > \.folders-scrim \{ max-width: none; \}/);
  });
});
