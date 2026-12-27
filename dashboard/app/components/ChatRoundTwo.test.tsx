// @vitest-environment jsdom
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { existsSync, readFileSync } from "fs";
import { join } from "path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ChatView from "./ChatView";
import { mergeNewest, type HistoryItem } from "@/lib/chatItems";
import type { TurnCardState } from "@/lib/chatMirror";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** The dashboard as the page sees it. Change the fields, then poll. */
let server: ReturnType<typeof fakeServer>;
let host: HTMLDivElement;
let root: Root;

function fakeServer() {
  return {
    agents: [
      { name: "main", label: "Robin", paused: null as null | object, restarting: false, busy: false },
    ],
    channels: [
      { id: "100", name: "general", default_agent: "main", description: "", direct: false, missing_manage_webhooks: false },
      { id: "101", name: "plants", default_agent: "main", description: "Plants", direct: false, missing_manage_webhooks: false },
    ],
    outage: null as number | null,
    items: [] as HistoryItem[],
    older: [] as HistoryItem[],
    card: null as TurnCardState | null,
    failing: new Set<string>(),
    down: false,
    calls: [] as Array<{ method: string; path: string; body: any }>,
  };
}

async function fakeFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const url = new URL(String(input), "http://dashboard");
  const method = init.method ?? "GET";
  const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
  server.calls.push({ method, path: url.pathname, body });
  const reply = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
  if (server.down) return reply({ error: "The agent server does not answer" }, 503);
  if (server.failing.has(url.pathname)) return reply({ error: "it broke" }, 500);
  switch (url.pathname) {
    case "/api/chat/channels":
      return reply({
        me: { name: "Sam", id: "7" },
        channels: server.channels,
        agents: server.agents,
        discord_outage_since: server.outage,
        webhook_missing_perm_message: "Posting under the bot name because it lacks Manage Webhooks.",
      });
    case "/api/chat/history":
      return url.searchParams.get("cursor")
        ? reply({ messages: server.older, hasMore: false, nextCursor: null })
        : reply({
            messages: server.items,
            hasMore: server.older.length > 0,
            nextCursor: server.older.length ? "older-1" : null,
          });
    case "/api/chat/turn-card":
      return reply({ card: server.card });
    case "/api/chat/upload":
      return reply({ filename: "note.txt", size: 4, content_type: "text/plain", url: "/api/chat/attachment?path=x", local_path: "/w/data/attachments/ab-note.txt" });
    case "/api/chat":
      return reply({ message_id: "dash-new", discord_status: "sending" });
    default:
      return reply({});
  }
}

const message = (messageId: string, content: string, extra: Partial<HistoryItem> = {}): HistoryItem => ({
  kind: "message",
  role: "user",
  messageId,
  content,
  ts: "2026-12-27 09:00:00",
  author: "Sam",
  authorId: "7",
  status: "sent",
  ...extra,
});

const card = (status: TurnCardState["status"], extra: Partial<TurnCardState> = {}): TurnCardState => ({
  turn_id: "turn-42",
  agent: "main",
  channel_id: "100",
  status,
  title: "Plan the week's dinners",
  started_at: Date.parse("2026-12-27T09:00:30Z") / 1000,
  items: [
    { text: "Read the recipes folder", status: "done" },
    { text: "Write the shopping list", status: "pending" },
  ],
  ...extra,
});

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  server = fakeServer();
  vi.stubGlobal("fetch", vi.fn(fakeFetch));
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const settle = async () => {
  for (let i = 0; i < 6; i++) await act(async () => void (await new Promise((r) => setTimeout(r, 0))));
};
const open = async () => {
  act(() => root.render(<ChatView />));
  await settle();
};
const poll = async () => {
  await act(async () => void vi.advanceTimersByTime(3000));
  await settle();
};
const text = () => host.textContent ?? "";
const state = () => host.querySelector('[data-testid="chat-state"]')?.textContent;
const button = (name: string) =>
  Array.from(host.querySelectorAll("button")).find(
    (b) => (b.getAttribute("aria-label") ?? b.textContent ?? "").trim() === name
  ) as HTMLButtonElement;
const press = async (name: string) => {
  expect(button(name), `button ${name}`).toBeDefined();
  await act(async () => button(name).click());
  await settle();
};
const box = () => host.querySelector("textarea") as HTMLTextAreaElement;
const type = async (value: string) => {
  const set = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!;
  await act(async () => {
    set.call(box(), value);
    box().dispatchEvent(new Event("input", { bubbles: true }));
  });
};
const posted = (path: string) => server.calls.filter((c) => c.method === "POST" && c.path === path);

describe("rows", () => {
  it("shows APP, reply, reaction, image, edit, deletion and mention, under the display name", async () => {
    server.items = [
      message("m1", "Why are the leaves yellow?", {
        author: "Alex",
        authorId: "11",
        attachments: [{ filename: "tomato.png", size: 1, content_type: "image/png", url: "/api/chat/file?message_id=m1", local_path: "" }],
      }),
      message("m1#reply", "Water less <@11>.", {
        role: "assistant",
        agent: "main",
        author: undefined,
        replyToAuthor: "Alex",
        replyToPreview: "Why are the leaves yellow?",
        reactions: [{ emoji: "👍", count: 2 }],
        editedAt: "2026-12-27 09:04:00",
      }),
      message("m3", "", { deleted: true }),
    ];
    await open();
    expect(text()).toContain("RobinAPP");
    expect(text()).toContain("@Alex");
    expect(text()).toContain("(edited)");
    expect(text()).toContain("Message deleted.");
    expect(text()).toContain("👍 2");
    expect(host.querySelector('img[alt="tomato.png"]')).not.toBeNull();
    expect(host.querySelector(".chat-av.agent .chat-mark")).not.toBeNull();
    expect(host.querySelector(".chat-av.alt")?.textContent).toBe("A");
    expect(state()).toBe("Robin is here");
  });

  it("says so when a turn ended without words", async () => {
    server.items = [message("1#reply", "", { role: "assistant", agent: "main", processed: 2 })];
    await open();
    expect(text()).toContain("Read it. Nothing to add.");
  });

  it("puts a turn's card at its place in time, never at the bottom once it is finished", async () => {
    server.items = [
      message("m1", "first"),
      { kind: "card", role: "assistant", content: "", ts: "2026-12-27 09:00:30", messageId: "card:turn-42", agent: "main", card: card("done") },
      message("m2", "later", { ts: "2026-12-27 09:10:00" }),
    ];
    server.card = card("done");
    await open();
    const rows = Array.from(host.querySelectorAll("article")).map((a) => a.dataset.messageId);
    expect(rows).toEqual(["m1", "card:turn-42", "m2"]);
    expect(host.querySelectorAll('[data-testid="turn-card"]')).toHaveLength(1);

    server.items = [message("m2", "later", { ts: "2026-12-27 09:10:00" })];
    await poll();
    expect(host.querySelectorAll('[data-testid="turn-card"]')).toHaveLength(0);
  });
});

describe("live state", () => {
  it("keeps the older pages over two polls", async () => {
    server.older = [message("old-1", "the old one", { ts: "2026-12-26 09:00:00" })];
    server.items = [message("m1", "newest")];
    await open();
    await press("Load older messages");
    expect(text()).toContain("the old one");
    await poll();
    server.items = [message("m1", "newest"), message("m2", "newer still", { ts: "2026-12-27 09:01:00" })];
    await poll();
    expect(text()).toContain("the old one");
    expect(text()).toContain("newer still");
    expect(button("Load older messages")).toBeUndefined();
  });

  it("starts again when the newest page no longer touches what is loaded", () => {
    const merged = mergeNewest([message("a", "a")], [message("z", "z", { ts: "2026-12-27 10:00:00" })], true);
    expect(merged.reset).toBe(true);
    expect(merged.items.map((i) => i.messageId)).toEqual(["z"]);
  });

  it("brings the outage banner and takes it away", async () => {
    server.items = [message("m1", "waiting one", { status: "pending_discord" })];
    await open();
    expect(host.querySelector('[role="status"]')).toBeNull();
    server.outage = Date.parse("2026-12-27T17:31:00Z") / 1000;
    await poll();
    expect(host.querySelector('[role="status"]')?.textContent).toContain("Discord is out of reach since");
    expect(state()).toBe("Discord is out of reach");
    expect(text()).toContain("Only here so far");
    server.outage = null;
    server.items = [message("m1", "waiting one")];
    await poll();
    expect(host.querySelector('[role="status"]')).toBeNull();
    expect(text()).not.toContain("Only here so far");
  });

  it("reads the permission line and the paused state with every poll", async () => {
    await open();
    server.channels[0].missing_manage_webhooks = true;
    server.agents[0].paused = { reason: "manual", until: null };
    await poll();
    expect(host.querySelector('[role="note"]')?.textContent).toContain("Manage Webhooks");
    expect(state()).toBe("Robin is paused");
    server.channels[0].missing_manage_webhooks = false;
    server.agents[0].paused = null;
    await poll();
    expect(host.querySelector('[role="note"]')).toBeNull();
    expect(state()).toBe("Robin is here");
  });

  it("says that the agent is restarting and that a queued message waits", async () => {
    server.items = [message("m1", "are you there", { processed: 0, agent: "main" })];
    await open();
    server.agents[0].restarting = true;
    await poll();
    expect(state()).toBe("Robin is restarting");
    expect(text()).toContain("Waiting. Robin reads it after the restart.");
    server.down = true;
    await poll();
    expect(state()).toBe("Robin is restarting");
  });
});

describe("without an agent or a server", () => {
  it("lets a channel that no agent answers in be read only", async () => {
    server.channels = [{ ...server.channels[0], id: "102", name: "signals", default_agent: "" }];
    server.items = [message("1", "Disk is full")];
    await open();
    expect(text()).toContain("Disk is full");
    expect(text()).toContain("No agent answers in #signals");
    expect(box()).toBeNull();
    expect(state()).toBe("");
  });

  it("says that the server does not answer when nothing was ever loaded", async () => {
    server.down = true;
    await open();
    expect(text()).toContain("The agent server does not answer");
  });
});

describe("controls", () => {
  it("sends, with Enter, to the channel and nothing the browser made up", async () => {
    await open();
    await type("Plan dinners");
    await act(async () => void box().dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })));
    await settle();
    expect(posted("/api/chat")[0].body).toEqual({
      channel_id: "100", content: "Plan dinners", attachments: [], mentions_agent: true,
    });
    expect(box().value).toBe("");
    expect(text()).toContain("Plan dinners");
  });

  it("asks whether to interrupt a busy agent", async () => {
    server.agents[0].busy = true;
    await open();
    expect(state()).toBe("Robin is working");
    await type("also this");
    await press("Send");
    expect(posted("/api/chat")).toHaveLength(0);
    await press("Queue it");
    expect(posted("/api/chat")[0].body.mentions_agent).toBe(false);
  });

  it("adds files, removes one and sends the rest", async () => {
    await open();
    const picker = host.querySelector('input[type="file"]') as HTMLInputElement;
    const clicked = vi.spyOn(picker, "click");
    await press("Add a file");
    expect(clicked).toHaveBeenCalled();
    Object.defineProperty(picker, "files", { configurable: true, value: [new File(["a"], "note.txt")] });
    await act(async () => void picker.dispatchEvent(new Event("change", { bubbles: true })));
    await settle();
    expect(text()).toContain("note.txt");
    await press("Remove note.txt");
    expect(host.querySelector(".chat-files")).toBeNull();

    const paste = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(paste, "clipboardData", { value: { files: [new File(["a"], "note.txt")] } });
    await act(async () => void box().dispatchEvent(paste));
    await settle();
    await press("Send");
    expect(posted("/api/chat/upload")).toHaveLength(2);
    expect(posted("/api/chat")[0].body.attachments[0].local_path).toContain("ab-note.txt");
  });

  it("shows Not sent with the reason, and tries again", async () => {
    server.items = [message("m1", "too long", { status: "failed", failReason: "Discord refused it: HTTP 400" })];
    await open();
    expect(text()).toContain("Not sent. Discord refused it: HTTP 400");
    await press("Try again");
    expect(posted("/api/chat/retry")[0].body).toEqual({ channel_id: "100", message_id: "m1" });

    server.failing.add("/api/chat");
    await type("never arrives");
    await press("Send");
    expect(text()).toContain("Not sent. it broke");
    server.failing.clear();
    const again = Array.from(host.querySelectorAll("button")).filter((b) => b.textContent === "Try again");
    await act(async () => again.at(-1)!.click());
    await settle();
    expect(posted("/api/chat")).toHaveLength(2);
  });

  it("answers a waiting question in words, and by a button", async () => {
    server.items = [{
      kind: "ask", role: "assistant", content: "", ts: "2026-12-27 09:00:00", messageId: "ask:a1", agent: "main",
      ask: { ask_id: "a1", kind: "blocking", question: "Which day?", options: ["Monday", "Tuesday"], agent: "main", created_at: 0 },
    }];
    server.card = card("waiting", { question: "Which day?" });
    await open();
    // one card for the question, not the turn card and a second box beside it
    expect(host.querySelectorAll(".chat-card")).toHaveLength(1);
    expect(host.querySelectorAll(".chat-card-q")).toHaveLength(1);
    await press("Tuesday");
    expect(posted("/api/chat/answer")[0].body).toEqual({ channel_id: "100", ask_id: "a1", index: 1 });

    const answer = Array.from(host.querySelectorAll('[data-testid="turn-card"] button')).find((b) => b.textContent === "Answer…") as HTMLButtonElement;
    await act(async () => answer.click());
    expect(host.querySelector(".chat-quoting")?.textContent).toContain("Which day?");
    expect(document.activeElement).toBe(box());
    await type("Friday");
    await press("Send");
    expect(posted("/api/chat/answer")[1].body).toEqual({ channel_id: "100", ask_id: "a1", text: "Friday" });
    expect(posted("/api/chat")).toHaveLength(0);
    expect(host.querySelector(".chat-quoting")).toBeNull();
  });

  it("stops the turn of a card", async () => {
    server.card = card("working");
    await open();
    await press("Stop");
    expect(posted("/api/chat/turn-card/stop")[0].body).toEqual({ turn_id: "turn-42" });
  });

  it("asks before clearing, says what is lost, and says when an action fails", async () => {
    await open();
    const menu = "Session: reload, clear, pause";
    await press(menu);
    await press("Clear");
    expect(host.querySelector('[role="alertdialog"]')?.textContent).toContain("forgets the conversation");
    await press("Keep it");
    expect(posted("/api/agents/main/reset")).toHaveLength(0);
    await press(menu);
    await press("Clear");
    await press("Clear session");
    expect(posted("/api/agents/main/reset")).toHaveLength(1);

    await press(menu);
    await press("Reload");
    server.failing.add("/api/agents/main/pause");
    await press(menu);
    await press("Pause");
    expect(host.querySelector('[role="alert"]')?.textContent).toContain("Could not pause Robin. it broke");
    expect(state()).toBe("Robin is here");

    server.agents[0].paused = { reason: "manual", until: null };
    await poll();
    await press(menu);
    await press("Resume");
    expect(posted("/api/agents/main/resume")).toHaveLength(1);
  });

  it("calls only routes that exist", async () => {
    server.older = [message("old-1", "old")];
    server.items = [message("m1", "x", { status: "failed" })];
    server.card = card("working");
    await open();
    await press("Load older messages");
    await press("Stop");
    await press("Try again");
    for (const action of ["Reload", "Pause"]) {
      await press("Session: reload, clear, pause");
      await press(action);
    }
    const api = join(__dirname, "../api");
    for (const call of server.calls) {
      const path = call.path.replace(/^\/api\//, "").replace(/^agents\/[^/]+/, "agents/[name]");
      const file = join(api, path, "route.ts");
      expect(existsSync(file), `${call.method} ${call.path}`).toBe(true);
      expect(readFileSync(file, "utf8")).toContain(`function ${call.method}(`);
    }
    // The ones the other tests press.
    for (const path of ["agents/[name]/reset", "agents/[name]/resume", "chat/upload", "chat/answer"]) {
      expect(existsSync(join(api, path, "route.ts")), path).toBe(true);
    }
  });

  it("changes channel, and reaches an agent without a Discord channel", async () => {
    server.channels.push({ id: "agent:helper", name: "Wren", default_agent: "helper", description: "", direct: true, missing_manage_webhooks: false });
    server.agents.push({ name: "helper", label: "Wren", paused: null, restarting: false, busy: false });
    await open();
    await act(async () => (host.querySelector(".chat-chan-btn") as HTMLButtonElement).click());
    const wren = Array.from(host.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')).at(-1)!;
    expect(wren.textContent).toContain("Only here, not in Discord");
    await act(async () => wren.click());
    await settle();
    expect(box().getAttribute("aria-label")).toBe("Message Wren");
    expect(server.calls.filter((c) => c.path === "/api/chat/history").length).toBe(2);
    await type("hello");
    await press("Send");
    expect(posted("/api/chat")[0].body.channel_id).toBe("agent:helper");
  });

  it("moves through both menus with the keyboard", async () => {
    await open();
    const key = async (el: Element, name: string) => {
      await act(async () => void el.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true })));
    };
    for (const [opener, label, count] of [
      [".chat-chan-btn", "Channels", 2],
      ['[aria-label="Session: reload, clear, pause"]', "Session actions", 3],
    ] as const) {
      const trigger = host.querySelector(opener) as HTMLButtonElement;
      await act(async () => trigger.click());
      const menu = host.querySelector(`[role="menu"][aria-label="${label}"]`)!;
      const items = Array.from(menu.querySelectorAll('[role="menuitem"]'));
      expect(items).toHaveLength(count);
      expect(document.activeElement).toBe(items[0]);
      await key(menu, "End");
      expect(document.activeElement).toBe(items[count - 1]);
      await key(menu, "ArrowDown");
      expect(document.activeElement).toBe(items[0]);
      await key(menu, "ArrowUp");
      await key(menu, "Home");
      expect(document.activeElement).toBe(items[0]);
      await key(menu, "Escape");
      expect(host.querySelector(`[role="menu"][aria-label="${label}"]`)).toBeNull();
      expect(document.activeElement).toBe(trigger);
    }
  });
});
