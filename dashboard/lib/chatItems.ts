/**
 * The items of a channel's history, their order, and how the page merges a new
 * poll into what it already holds. Pure: the server and the browser both use it.
 */

import type { ChatAttachment } from "@/lib/chatMessage";
import type { ChatReaction, HistoryCursor, TurnCardState } from "@/lib/chatMirror";

export interface OpenAsk {
  ask_id: string;
  /** "blocking": a turn waits for it; words of one's own reach it too. */
  kind: "blocking" | "ask";
  question: string;
  options: string[];
  agent: string;
  message_id?: string | null;
  created_at: number;
}

export type SendStatus = "sending" | "pending_discord" | "sent" | "failed";

export interface HistoryItem {
  kind: "message" | "card" | "ask";
  role: "user" | "assistant";
  content: string;
  /** UTC, "YYYY-MM-DD HH:MM:SS". */
  ts: string;
  messageId: string;
  agent?: string;
  author?: string;
  authorId?: string;
  isBot?: boolean;
  source?: "discord" | "dashboard" | "agent";
  status?: SendStatus;
  failReason?: string;
  /** message_queue.processed: 0 queued, 1 in progress, 2 done, 3 crashed, 4 skipped. */
  processed?: number;
  turnEndedAt?: string;
  /** The queue row an answer is streamed from. */
  queueId?: string;
  attachments?: ChatAttachment[];
  replyToAuthor?: string;
  replyToPreview?: string;
  reactions?: ChatReaction[];
  editedAt?: string;
  deleted?: boolean;
  card?: TurnCardState;
  ask?: OpenAsk;
}

/** Order of items that share a second: question, its card, its asks, the answer. */
function rankOf(item: HistoryItem): number {
  if (item.kind === "card") return 1;
  if (item.kind === "ask") return 2;
  return item.role === "user" ? 0 : 3;
}

export function cursorFor(item: HistoryItem): HistoryCursor {
  return { ts: item.ts, id: `${rankOf(item)}|${item.messageId}` };
}

export function compareItems(a: HistoryItem, b: HistoryItem): number {
  const x = cursorFor(a);
  const y = cursorFor(b);
  if (x.ts !== y.ts) return x.ts < y.ts ? -1 : 1;
  return x.id < y.id ? -1 : x.id > y.id ? 1 : 0;
}

export function sqlTime(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toISOString().slice(0, 19).replace("T", " ");
}

/**
 * The newest page over what is already loaded, merged by id. The page is the
 * truth for its own span; older items, loaded by "Load older", stay. `reset`
 * says the two no longer touch, so the older ones had to go.
 */
export function mergeNewest(
  loaded: HistoryItem[],
  page: HistoryItem[],
  hasMore: boolean
): { items: HistoryItem[]; reset: boolean } {
  if (!hasMore || !page.length || !loaded.length) return { items: page, reset: false };
  const inPage = new Set(page.map((i) => i.messageId));
  if (!loaded.some((i) => inPage.has(i.messageId))) return { items: page, reset: true };
  const older = loaded.filter((i) => !inPage.has(i.messageId) && compareItems(i, page[0]) < 0);
  return { items: [...older, ...page], reset: false };
}

/** An older page in front of what is loaded. */
export function mergeOlder(loaded: HistoryItem[], page: HistoryItem[]): HistoryItem[] {
  const have = new Set(loaded.map((i) => i.messageId));
  return [...page.filter((i) => !have.has(i.messageId)), ...loaded];
}

/** Discord shows no Markdown tables; neither does the page. Keep their columns. */
export function fenceTables(text: string): string {
  if (!/^\s*\|.*\|\s*$/m.test(text) || text.includes("```")) return text;
  return text.replace(/(?:^[ \t]*\|.*\|[ \t]*(?:\n|$))+/gm, (block) => {
    const tail = block.endsWith("\n") ? "\n" : "";
    return "```\n" + block.replace(/\n$/, "") + "\n```" + tail;
  });
}
