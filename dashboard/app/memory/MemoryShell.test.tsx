// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { EMPTY_VIEW } from "@/lib/memoryView";
import MemoryShell, { summaryText } from "./MemoryShell";
import { factDate } from "./MemoryMap";
import { lastRunTitle, overTime } from "./MemoryHowItWorks";
import { initialTabFor } from "./tabs";

// jsdom has no canvas: the engine is replaced and its calls recorded.
const engine = vi.hoisted(() => ({
  ctrl: {
    select: vi.fn(), mark: vi.fn(), light: vi.fn(), only: vi.fn(), fit: vi.fn(),
    zoom: vi.fn(), setInsets: vi.fn(), resize: vi.fn(), destroy: vi.fn(),
  },
  create: vi.fn(),
}));
vi.mock("./mapEngine", async () => ({
  ...(await vi.importActual<typeof import("./mapEngine")>("./mapEngine")),
  createMap: engine.create,
}));
vi.mock("next/link", () => ({ default: (p: { children: unknown }) => p.children }));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const node = (id: number, name: string, group: string, facts: number) => ({
  id, name, group, kind: group === "People" ? "person" : "thing", facts, radius: 9, x: id * 30, y: 0, latest: [],
});
const FULL = {
  entities: [node(1, "Rowan", "People", 40), node(2, "Green Bike", "Things", 12), node(3, "Lake Cabin", "Places", 8)],
  links: [{ source: 1, target: 2, weight: 2 }],
  total_entities: 14,
  total_facts: 60,
  omitted: 0,
};
const FACTS = [
  { id: 21, kind: "fact", content: "Rowan rides the green bike to work", created_at: "2026-03-04T12:00:00Z", channel: "general", agent: "main" },
  { id: 20, kind: "fact", content: "Rowan likes oat milk", created_at: "2026-03-01T12:00:00Z", channel: null, agent: "main" },
];
const DETAIL = {
  entity: { id: 1, name: "Rowan", kind: "person" },
  aliases: [],
  counts: { fact: 40, episode: 0, pattern: 0 },
  neighbors: [{ id: 2, name: "Green Bike", kind: "thing", relation: "owns", direction: "out", weight: 2 }],
};
const PREVIEW = {
  results: [
    { id: 21, kind: "fact", content: "Rowan rides the green bike to work", subject: "Rowan", map_entity: 1, place: 0, created_at: "2026-03-04T12:00:00Z", score: 1, private: false },
    { id: 33, kind: "fact", content: "The bike is kept at the cabin", subject: "Green Bike", map_entity: 2, place: 3, created_at: null, score: 0.6, private: true },
  ],
};
const STATUS = { last_consolidation: null };

type Reply = { status: number; body: unknown } | "hang";
let replies: Record<string, Reply>;
let calls: { url: string; init?: RequestInit }[];
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  replies = {
    "/api/memory/map": { status: 200, body: FULL },
    "/api/memory/status": { status: 200, body: STATUS },
    "/api/memory/entities/1": { status: 200, body: DETAIL },
    "/api/memory/observations": { status: 200, body: { observations: FACTS, next: null } },
    "/api/memory/recall-preview": { status: 200, body: PREVIEW },
    "/api/memory/entities": { status: 200, body: { entities: [], next: null } },
  };
  calls = [];
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const reply = replies[url.split("?")[0]];
    if (reply === "hang") return new Promise(() => {});
    const { status, body } = reply ?? { status: 404, body: {} };
    return Promise.resolve({ ok: status < 300, status, json: async () => body });
  });
  engine.create.mockReset().mockReturnValue(engine.ctrl);
  Object.values(engine.ctrl).forEach((f) => f.mockClear());
  window.history.replaceState(null, "", "/memory");
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const flush = () => act(async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); });
async function mount(tab: "map" | "list" | "how" = "map") {
  act(() => root.render(<MemoryShell initialView={EMPTY_VIEW} initialTab={tab} assistantName="Juniper" />));
  await flush();
}
const $ = <T extends HTMLElement = HTMLElement>(sel: string) => host.querySelector<T>(sel)!;
const button = (text: string) =>
  Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.trim().startsWith(text))!;
async function click(el: HTMLElement) {
  await act(async () => el.click());
  await flush();
}
async function press(el: Element, key: string) {
  await act(async () => {
    el.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  });
  await flush();
}
async function type(value: string) {
  const input = $<HTMLInputElement>(".mnem-search-input");
  await act(async () => {
    input.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  return input;
}

describe("tabs", () => {
  it("opens on the map, with three tabs", async () => {
    await mount();
    const tabs = Array.from(host.querySelectorAll('[role="tab"]'));
    expect(tabs.map((t) => t.textContent)).toEqual(["Map", "List", "How it works"]);
    expect(tabs.map((t) => t.getAttribute("aria-selected"))).toEqual(["true", "false", "false"]);
    expect($("#panel-map canvas")).not.toBeNull();
    expect(host.querySelector("#panel-list")).toBeNull();
    expect($(".sum").textContent).toBe("60 facts about 14 people, places and things");
  });

  it("List is the present page, and the map is kept behind it", async () => {
    await mount();
    await click(button("List"));
    expect($("#panel-list").hidden).toBe(false);
    expect($("#panel-list h1").textContent).toBe("Memory");
    expect($("#panel-map").hidden).toBe(true);
    expect(window.location.search).toBe("?tab=list");
    await click(button("Map"));
    expect(window.location.search).toBe("");
    expect(engine.create).toHaveBeenCalledTimes(1);
  });

  it("arrow keys move between tabs and take focus", async () => {
    await mount();
    await press($('[role="tablist"]'), "ArrowRight");
    expect(document.activeElement?.textContent).toBe("List");
    await press($('[role="tablist"]'), "End");
    expect(document.activeElement?.textContent).toBe("How it works");
    await press($('[role="tablist"]'), "ArrowRight");
    expect(document.activeElement?.textContent).toBe("Map");
    expect(host.querySelectorAll('[role="tab"][tabindex="0"]')).toHaveLength(1);
  });

  it("a link to a filtered list still opens the list", () => {
    const params = (qs: string) => new URLSearchParams(qs);
    expect(initialTabFor(params(""))).toBe("map");
    expect(initialTabFor(params("q=bike"))).toBe("list");
    expect(initialTabFor(params("entity=4&tab=how"))).toBe("how");
    expect(initialTabFor(params("tab=nonsense"))).toBe("map");
  });
});

describe("map states", () => {
  it("loading", async () => {
    replies["/api/memory/map"] = "hang";
    await mount();
    expect($('.mnem [role="status"]').textContent).toContain("Loading the map");
    expect(host.querySelector("canvas")).toBeNull();
  });

  it("error, and Try again loads it", async () => {
    replies["/api/memory/map"] = { status: 502, body: {} };
    await mount();
    expect($('.mnem [role="alert"]').textContent).toContain("The map did not load.");
    replies["/api/memory/map"] = { status: 200, body: FULL };
    await click(button("Try again"));
    expect(host.querySelector('.mnem [role="alert"]')).toBeNull();
    expect($("canvas")).not.toBeNull();
  });

  it("full", async () => {
    await mount();
    expect($(".mnem-hint").textContent).toBe("Each dot is one fact. The newest is in the center.");
    expect(Array.from(host.querySelectorAll(".mnem-pill")).map((p) => p.textContent)).toEqual(["People", "Work", "Things", "Places"]);
    expect(button("Whole map")).toBeTruthy();
    await click(button("Places"));
    expect(engine.ctrl.only).toHaveBeenLastCalledWith("Places");
  });

  it("new installation", async () => {
    replies["/api/memory/map"] = { status: 200, body: { ...FULL, total_entities: 3, total_facts: 13 } };
    await mount();
    expect($(".sum").textContent).toBe("13 facts so far");
    expect($(".mnem-hint").textContent).toContain("that you gave in setup");
  });

  it("nothing yet", async () => {
    replies["/api/memory/map"] = { status: 200, body: { entities: [], links: [], total_entities: 0, total_facts: 0, omitted: 0 } };
    await mount();
    expect($(".mnem-center").textContent).toBe("No facts yet. The map grows as you talk.");
    expect(engine.create).not.toHaveBeenCalled();
  });

  it("says how many are left out", async () => {
    replies["/api/memory/map"] = { status: 200, body: { ...FULL, total_entities: 3400, omitted: 400 } };
    await mount();
    expect($(".mnem-hint").textContent).toContain("400 are left out");
  });

  it("one entity open, and reading one of its facts", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-06-01T12:00:00Z"));
    await mount();
    await click($(".mnem-names button"));
    expect($(".mnem-panel h2").textContent).toBe("Rowan");
    expect($(".mnem-panel .mnem-subtitle").textContent).toBe("Person, 40 facts, 1 connection");
    expect($(".mnem-link-row").textContent).toBe("ownsGreen Bike");
    expect($(".mnem-fact small").textContent).toBe("March 4, from #general");
    expect(engine.ctrl.select).toHaveBeenCalledWith(1, true);

    await click($(".mnem-fact"));
    expect($(".mnem-fact").getAttribute("aria-pressed")).toBe("true");
    expect($(".mnem-fact small").textContent).toContain("noted by main");
    expect(engine.ctrl.mark).toHaveBeenLastCalledWith(1, 0, true);
  });

  it("an entity that does not load offers Try again", async () => {
    replies["/api/memory/entities/1"] = { status: 502, body: {} };
    await mount();
    await click($(".mnem-names button"));
    expect($(".mnem-panel").textContent).toContain("The facts did not load.");
    replies["/api/memory/entities/1"] = { status: 200, body: DETAIL };
    await click(button("Try again"));
    expect($(".mnem-fact")).not.toBeNull();
  });

  it("a dot clicked on the canvas opens its fact, paging back to it", async () => {
    await mount();
    replies["/api/memory/observations"] = { status: 200, body: { observations: FACTS, next: "a:20" } };
    const handlers = engine.create.mock.calls[0][2];
    await act(async () => handlers.fact(1, 3));
    await flush();
    // two facts a page: dot 3 is on the second one
    expect(calls.filter((c) => c.url.startsWith("/api/memory/observations")).map((c) => c.url)).toEqual([
      "/api/memory/observations?entity=1&limit=50",
      "/api/memory/observations?entity=1&limit=50&cursor=a%3A20",
    ]);
    expect(host.querySelectorAll(".mnem-fact")[3].getAttribute("aria-pressed")).toBe("true");
  });
});

describe("keyboard and screen reader", () => {
  it("offers every name as text, with one tab stop", async () => {
    await mount();
    const nav = $('nav[aria-label="Names on the map"]');
    expect(nav.textContent).toContain("14 names and 60 facts");
    const names = Array.from(nav.querySelectorAll("button"));
    expect(names.map((b) => b.querySelector(".mnem-menu-name")!.textContent)).toEqual(["Rowan", "Green Bike", "Lake Cabin"]);
    expect(names[0].textContent).toContain("People, 40 facts, 1 connection");
    expect(names.map((b) => b.tabIndex)).toEqual([0, -1, -1]);
    expect($("canvas").getAttribute("aria-hidden")).toBe("true");
  });

  it("arrows move, Enter opens, Escape returns to the name", async () => {
    await mount();
    const [first, second] = Array.from(host.querySelectorAll<HTMLButtonElement>(".mnem-names button"));
    await act(async () => first.focus());
    await press(first, "ArrowDown");
    expect(document.activeElement).toBe(second);
    expect(engine.ctrl.select).toHaveBeenLastCalledWith(2);
    await press(second, "ArrowUp");
    expect(document.activeElement).toBe(first);
    await click(first); // what Enter does on a button
    expect(document.activeElement).toBe($(".mnem-panel h2"));
    await press(document.activeElement!, "Escape");
    expect(host.querySelector(".mnem-panel")).toBeNull();
    expect(document.activeElement).toBe(first);
  });

  it("the search box finds a name", async () => {
    await mount();
    const input = await type("cab");
    expect($('[role="option"]').textContent).toContain("Lake Cabin");
    await type("row");
    await press(input, "Enter");
    expect($(".mnem-panel h2").textContent).toBe("Rowan");
  });

  it("the search box shows what would be recalled for a message", async () => {
    await mount();
    const input = await type("when does Rowan ride?");
    expect($('[role="option"]').textContent).toBe("What would Juniper recall for this?");
    await press(input, "Enter");
    const post = calls.find((c) => c.url === "/api/memory/recall-preview")!;
    expect(JSON.parse(String(post.init!.body))).toEqual({ message: "when does Rowan ride?" });
    expect($(".mnem-panel h2").textContent).toBe("What Juniper would recall");
    expect($(".mnem-panel .mnem-subtitle").textContent).toBe("2 facts for this message, strongest first");
    expect(host.querySelectorAll(".mnem-fact")[1].textContent).toContain("Private: only in private channels");
    expect(engine.ctrl.light).toHaveBeenLastCalledWith(
      expect.objectContaining({ entities: [[1, 1], [2, 0.6]], links: [[1, 2]] })
    );
  });

  it("says when nothing would be recalled", async () => {
    replies["/api/memory/recall-preview"] = { status: 200, body: { results: [] } };
    await mount();
    await press(await type("thanks"), "Enter");
    expect($(".mnem-panel .mnem-subtitle").textContent).toBe("Nothing for this message");
  });
});

describe("how it works", () => {
  it("says the first night has not come", async () => {
    await mount("how");
    expect(host.textContent).toContain("The first night has not come yet.");
    expect(host.textContent).toContain("Facts and notes stay until someone removes them.");
    expect(host.textContent).toContain("To change it, tell Juniper");
  });

  it("shows last night's counts from the nightly job's record", async () => {
    replies["/api/memory/status"] = {
      status: 200,
      body: {
        last_consolidation: {
          started: new Date().toISOString(),
          episodes: { created: 4, skipped_existing: 1, skipped_empty: 2, over_cap: 0 },
          dedup: { merged: 3 },
          decay: { decayed: 90, moved_back: 5 },
          prune: { archived: 0, deleted: 0, returned: 0, delete_after_days: null },
        },
      },
    };
    await mount("how");
    expect(Array.from(host.querySelectorAll(".stat")).map((s) => s.textContent)).toEqual([
      "Conversations read7", "Notes written4", "Same facts joined3", "Notes moved to the back5",
    ]);
  });

  it("is honest when this install deletes old notes", () => {
    expect(overTime(30)).toContain("deleted 30 days later");
    expect(overTime(null)).not.toContain("deleted");
  });

  it("dates an old run instead of calling it last night", () => {
    const now = new Date("2026-03-10T12:00:00");
    expect(lastRunTitle("2026-03-10T03:00:00", now)).toBe("Last night, 3:00 am");
    expect(lastRunTitle("2026-03-02T03:00:00", now)).toBe("Last run, March 2, 3:00 am");
    expect(lastRunTitle(undefined, now)).toBe("Last night");
    expect(factDate("2025-12-23 09:00:00", now)).toBe("December 23, 2025");
    expect(factDate(null, now)).toBe("Date unknown");
    expect(summaryText(null)).toBe("");
  });
});
