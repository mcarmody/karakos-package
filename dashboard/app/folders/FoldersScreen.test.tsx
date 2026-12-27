// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import type { FoldersView } from "@/lib/foldersView";
import FoldersScreen, { sinceText } from "./FoldersScreen";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const recipes = { name: "Recipes", mount: "Recipes", level: "change" as const, under: "Documents", since: "2026-12-19", stopping: false };
const photos = { name: "Family photos", mount: "Family-photos", level: "look" as const, under: "Pictures", since: "2026-12-27", stopping: false };
const LIST: FoldersView = { available: true, computer: "Studio computer", folders: [recipes, photos], requests: [] };
const ASKING: FoldersView = {
  ...LIST,
  folders: [recipes],
  requests: [{ id: "0123456789", agent: "Hearth", folder: "Family photos", level: "look", reason: "To pick the best photos. <b>now</b>" }],
};

let host: HTMLDivElement;
let root: Root;
let view: FoldersView;
let status: number;
let posts: { url: string; body: unknown }[];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-27T12:00:00"));
  view = LIST;
  status = 200;
  posts = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts.push({ url, body: JSON.parse(String(init.body)) });
      return new Response("{}", { status: 200 });
    }
    return new Response(JSON.stringify(view), { status });
  }));
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const show = () => act(async () => root.render(<FoldersScreen assistantName="Hearth" />));
const text = () => document.body.textContent ?? "";
const buttons = () => Array.from(document.querySelectorAll("button"));
const named = (name: string) => buttons().filter((b) => b.textContent === name);
const click = (el: Element) => act(async () => (el as HTMLElement).click());
const sheet = () => document.querySelector('[role="dialog"]');

describe("Shared folders page", () => {
  it("the list: each folder with where, since, level and Stop sharing", async () => {
    await show();
    expect(text()).toContain("Karakos lives in a virtual machine on Studio computer. Of that computer, it can open only these folders.");
    expect(text()).toContain("Documents, since December 19");
    expect(text()).toContain("Pictures, since today");
    expect(text()).toContain("Look and change");
    expect(text()).toContain("Look only");
    expect(named("Stop sharing")).toHaveLength(2);
    expect(text()).toContain("To share another folder");
    expect(sheet()).toBeNull();
  });

  it("empty", async () => {
    view = { ...LIST, folders: [] };
    await show();
    expect(text()).toContain("It cannot open any folder of that computer.");
    expect(text()).toContain("No folders shared");
    expect(named("Stop sharing")).toHaveLength(0);
  });

  it("a request waits: where to answer and Refuse, no Allow", async () => {
    view = ASKING;
    await show();
    expect(text()).toContain("Hearth asks for Family photos");
    expect(text()).toContain("To answer, open Karakos on Studio computer.");
    expect(text()).toContain("Look only.");
    // The agent's text is text, not markup.
    expect(text()).toContain("<b>now</b>");
    expect(document.querySelector(".folders-req b")).toBeNull();
    expect(buttons().some((b) => /allow|answer/i.test(b.textContent ?? ""))).toBe(false);
    await click(named("Refuse")[0]);
    expect(posts).toEqual([{ url: "/api/folders/refuse", body: { id: "0123456789" } }]);
  });

  it("a request without a folder name", async () => {
    view = { ...ASKING, requests: [{ ...ASKING.requests[0], folder: null }] };
    await show();
    expect(text()).toContain("Hearth asks for a folder");
  });

  it("the sheet: Keep and Escape change nothing", async () => {
    await show();
    await click(named("Stop sharing")[0]);
    expect(sheet()?.textContent).toContain("Stop sharing Recipes?");
    expect(sheet()?.textContent).toContain("Hearth loses it now: the virtual machine restarts and its current work stops. Your files stay where they are.");
    expect(sheet()?.textContent).toContain("What Hearth already copied or remembers stays with Hearth.");
    expect(document.activeElement?.textContent).toBe("Keep");
    await click(named("Keep")[0]);
    expect(sheet()).toBeNull();
    await click(named("Stop sharing")[0]);
    await act(async () => { document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })); });
    expect(sheet()).toBeNull();
    expect(posts).toEqual([]);
  });

  it("the sheet: Stop sharing sends the mount, and the row says when it stops", async () => {
    await show();
    await click(named("Stop sharing")[1]);
    view = { ...LIST, folders: [recipes, { ...photos, stopping: true }] };
    await click(sheet()!.querySelector(".danger")!);
    expect(posts).toEqual([{ url: "/api/folders/stop", body: { mount: "Family-photos" } }]);
    expect(sheet()).toBeNull();
    expect(text()).toContain("Stops when the virtual machine restarts.");
    expect(named("Stop sharing")).toHaveLength(1);
  });

  it("an installation that shares nothing", async () => {
    view = { available: false, computer: null, folders: [], requests: [] };
    await show();
    expect(text()).toContain("This installation shares no folders of a computer.");
  });

  it("403: no folder name", async () => {
    status = 403;
    await show();
    expect(text()).toContain("This account cannot see the shared folders.");
    expect(text()).not.toContain("Recipes");
  });

  it("dates", () => {
    const now = new Date("2026-12-27T12:00:00");
    expect(sinceText("2026-12-27", now)).toBe("since today");
    expect(sinceText("2025-01-02", now)).toBe("since January 2, 2025");
    expect(sinceText("soon", now)).toBe("");
  });
});
