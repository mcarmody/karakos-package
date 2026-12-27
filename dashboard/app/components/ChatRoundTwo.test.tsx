// @vitest-environment jsdom
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ChatView, { type MirrorMessage } from "./ChatView";
import type { TurnCardState } from "@/lib/chatMirror";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => {
    root.unmount();
  });
  host.remove();
  vi.restoreAllMocks();
});

const baseChannels = [
  { name: "general", id: "100", default_agent: "hearth", description: "You and Hearth" },
  { name: "garden", id: "101", default_agent: "sprout", description: "Garden agent" },
];

const workingCard: TurnCardState = {
  turn_id: "turn-42",
  agent: "hearth",
  channel_id: "100",
  status: "working",
  title: "Plan the week's dinners",
  started_at: Math.floor(Date.now() / 1000) - 60,
  last_step: "Reading recipes.md",
  items: [
    { text: "Read the recipes folder", status: "done", started_at: 10, ended_at: 50 },
    { text: "Pick dinners without nuts", status: "active" },
    { text: "Write the shopping list", status: "pending" },
  ],
};

function renderView(node: React.ReactElement) {
  act(() => {
    root.render(node);
  });
}

describe("ChatView — round-two row types, states, and menu keyboards", () => {
  it("renders mixed row types: APP tag, replies, reactions, image, edited, deleted, mentions", () => {
    const messages: MirrorMessage[] = [
      {
        role: "user",
        messageId: "m1",
        author: "Maya",
        authorId: "11",
        content: "Why are the lower leaves yellow?",
        ts: "2026-12-27 09:02:00",
        attachments: [
          {
            filename: "tomato.png",
            size: 1200,
            content_type: "image/png",
            url: "/api/chat/file?message_id=m1",
          },
        ],
      },
      {
        role: "assistant",
        messageId: "m2",
        author: "Hearth",
        isBot: true,
        content: "Skip two days of watering <@11>.",
        ts: "2026-12-27 09:03:00",
        replyToAuthor: "Maya",
        replyToPreview: "Why are the lower leaves yellow?",
        reactions: [{ emoji: "👍", count: 1 }],
        editedAt: "2026-12-27 09:04:00",
      },
      {
        role: "user",
        messageId: "m3",
        author: "Maya",
        content: "",
        deleted: true,
        ts: "2026-12-27 09:05:00",
      },
    ];

    renderView(
      <ChatView
        disablePolling
        initialChannels={baseChannels}
        initialMessages={messages}
      />
    );
    const text = host.textContent || "";
    expect(text).toContain("APP");
    expect(text).toContain("Why are the lower leaves yellow?");
    expect(host.querySelector('img[alt="tomato.png"]')).not.toBeNull();
    expect(text).toContain("@Maya");
    expect(text).toContain("(edited)");
    expect(text).toContain("Message deleted.");
    expect(text).toContain("👍 1");
  });

  it("renders working checklist card with turn-scoped Stop button", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ outcome: "stopped", stopped: true }), { status: 200 })
    );
    renderView(
      <ChatView
        disablePolling
        initialChannels={baseChannels}
        initialMessages={[]}
        initialCard={workingCard}
      />
    );
    expect(host.textContent).toContain("Plan the week's dinners");
    expect(host.textContent).toContain("Working, 1 of 3 done");
    expect(host.textContent).toContain("Reading recipes.md");

    const stopBtn = Array.from(host.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Stop"
    );
    expect(stopBtn).toBeDefined();
    await act(async () => {
      stopBtn!.click();
    });
    expect(fetchSpy).toHaveBeenCalledWith(
      "/api/chat/turn-card/stop",
      expect.objectContaining({
        method: "POST",
        body: expect.stringContaining("turn-42"),
      })
    );
  });

  it("renders offline banner, Only here so far, failed Try again, missing webhook perm, and Load older", () => {
    const messages: MirrorMessage[] = [
      {
        role: "user",
        messageId: "m-off",
        author: "Maya",
        content: "Plan dinners",
        ts: "2026-12-27 17:40:00",
        status: "pending_discord",
      },
      {
        role: "user",
        messageId: "m-fail",
        author: "Maya",
        content: "Add summer photos",
        ts: "2026-12-27 17:52:00",
        status: "failed",
      },
    ];
    renderView(
      <ChatView
        disablePolling
        initialChannels={baseChannels}
        initialMessages={messages}
        initialOfflineSince="5:31 pm"
        initialMissingWebhookPerm
        initialHasMore
      />
    );
    expect(host.querySelector('[role="status"]')?.textContent).toContain(
      "Discord is out of reach since 5:31 pm"
    );
    expect(host.textContent).toContain("Only here so far");
    expect(host.textContent).toContain("Try again");
    expect(host.querySelector('[role="note"]')?.textContent).toContain("Manage Webhooks");
    expect(host.textContent).toContain("Load older messages");
  });

  it("supports keyboard navigation in both channel menu and session menu", () => {
    renderView(
      <ChatView
        disablePolling
        initialChannels={baseChannels}
        initialMessages={[]}
      />
    );

    const keyDown = (el: Element, key: string) => {
      act(() => {
        el.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
      });
    };

    // Channel menu
    const chanBtn = host.querySelector(".chat-chan-btn") as HTMLButtonElement;
    act(() => chanBtn.click());
    const chanMenu = host.querySelector('[role="menu"][aria-label="Channels"]')!;
    const chanItems = Array.from(chanMenu.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
    expect(document.activeElement).toBe(chanItems[0]);
    keyDown(chanMenu, "ArrowDown");
    expect(document.activeElement).toBe(chanItems[1]);
    keyDown(chanMenu, "Home");
    expect(document.activeElement).toBe(chanItems[0]);
    keyDown(chanMenu, "End");
    expect(document.activeElement).toBe(chanItems[1]);
    keyDown(chanMenu, "Escape");
    expect(host.querySelector('[role="menu"][aria-label="Channels"]')).toBeNull();
    expect(document.activeElement).toBe(chanBtn);

    // Session "…" menu (Reload, Clear, Pause)
    const sessionBtn = host.querySelector(
      'button[aria-label="Session: reload, clear, pause"]'
    ) as HTMLButtonElement;
    act(() => sessionBtn.click());
    const sessMenu = host.querySelector('[role="menu"][aria-label="Session actions"]')!;
    const sessItems = Array.from(sessMenu.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
    expect(sessItems.map((el) => el.textContent?.trim())).toEqual(["Reload", "Clear", "Pause"]);
    keyDown(sessMenu, "ArrowDown");
    expect(document.activeElement).toBe(sessItems[1]);
    keyDown(sessMenu, "ArrowUp");
    expect(document.activeElement).toBe(sessItems[0]);
    keyDown(sessMenu, "Escape");
    expect(host.querySelector('[role="menu"][aria-label="Session actions"]')).toBeNull();
    expect(document.activeElement).toBe(sessionBtn);
  });
});
