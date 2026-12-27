/**
 * One channel's history: what was said there (channel_messages), what the
 * agents were asked and answered (message_queue) and their turn cards, merged
 * into one list in which every message appears once.
 */

import { AGENT_SERVER_DB, openDb } from "@/lib/db";
import { parseAttachmentsColumn, type ChatAttachment } from "@/lib/chatAttachments";
import {
  compareItems,
  cursorFor,
  sqlTime,
  type HistoryItem,
  type OpenAsk,
  type SendStatus,
} from "@/lib/chatItems";
import { isPassResponse } from "@/lib/chatMessage";
import type { ChatReaction, HistoryCursor, TurnCardState } from "@/lib/chatMirror";
import type { ChatChannel, VisibleChat } from "@/lib/visibleChannels";

interface QueueRow {
  message_id: string;
  agent: string;
  channel: string;
  channel_id: string | null;
  server: string | null;
  author: string | null;
  author_id: string | null;
  is_bot: number | null;
  content: string;
  response: string | null;
  created_at: string;
  processed_at: string | null;
  processed: number;
  discord_response_id: string | null;
  attachments: string | null;
}

interface MirrorRow {
  message_id: string;
  channel_id: string;
  agent: string | null;
  author: string;
  author_id: string;
  is_bot: number;
  content: string;
  reply_to_author: string | null;
  reply_to_preview: string | null;
  attachments: string | null;
  reactions: string | null;
  source: string;
  status: string;
  fail_reason: string | null;
  edited_at: string | null;
  deleted: number;
  created_at: string;
}

const COMPLETE = 2;

/** Queue rows the server made up itself: their text is nobody's message. */
const SYNTHETIC_RE = /^(edit:|reaction:|first-greeting-|dash-answer-)/;

function parseReactions(raw: string | null): ChatReaction[] {
  try {
    const parsed = JSON.parse(raw || "[]");
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((r) => r && typeof r.emoji === "string" && Number(r.count) > 0)
      .map((r) => ({ emoji: String(r.emoji), count: Number(r.count) }));
  } catch {
    return [];
  }
}

/** Attachments of a mirrored row: local files as they are, Discord's through /api/chat/file. */
function mirrorAttachments(row: MirrorRow): ChatAttachment[] {
  let parsed: unknown;
  try {
    parsed = JSON.parse(row.attachments || "[]");
  } catch {
    return [];
  }
  if (!Array.isArray(parsed)) return [];
  return parsed
    .filter((a): a is Record<string, unknown> => Boolean(a) && typeof a === "object")
    .map((a) => {
      const localPath = typeof a.local_path === "string" ? a.local_path : "";
      let url: string;
      if (localPath) {
        url = `/api/chat/attachment?path=${encodeURIComponent(localPath)}`;
      } else {
        const qs = new URLSearchParams({ message_id: row.message_id });
        if (typeof a.id === "string" && a.id) qs.set("attachment_id", a.id);
        qs.set("channel_id", row.channel_id);
        url = `/api/chat/file?${qs.toString()}`;
      }
      return {
        filename: String(a.filename || "file"),
        size: Number(a.size) || 0,
        content_type: String(a.content_type || "application/octet-stream"),
        url,
        local_path: localPath,
      };
    });
}

function mirrorExtras(row: MirrorRow): Partial<HistoryItem> {
  const reactions = parseReactions(row.reactions);
  return {
    ...(reactions.length ? { reactions } : {}),
    ...(row.edited_at ? { editedAt: row.edited_at } : {}),
    ...(row.deleted ? { deleted: true } : {}),
    ...(row.reply_to_author ? { replyToAuthor: row.reply_to_author } : {}),
    ...(row.reply_to_preview ? { replyToPreview: row.reply_to_preview } : {}),
    ...(row.fail_reason ? { failReason: row.fail_reason } : {}),
  };
}

function replyText(response: string | null): string {
  const text = response ?? "";
  if (isPassResponse(text) || /^\s*REACT:/.test(text)) return "";
  return text;
}

export interface HistoryPage {
  messages: HistoryItem[];
  hasMore: boolean;
  oldest: HistoryCursor | null;
}

export async function loadHistory(
  view: VisibleChat,
  channel: ChatChannel,
  opts: { limit: number; cursor: HistoryCursor | null; asks: OpenAsk[] }
): Promise<HistoryPage> {
  const { limit, cursor, asks } = opts;
  const cap = limit * 2;
  const agentOk = (shard: string | null | undefined) => !view.restricted || view.mayUseAgent(shard || "");
  const db = await openDb(AGENT_SERVER_DB);
  let queue: QueueRow[] = [];
  let mirrored: MirrorRow[] = [];
  let cards: Array<{ turn_id: string; state_json: string }> = [];
  const linked = new Map<string, MirrorRow>();
  // Where a source was cut off: nothing older than this is complete.
  const floors: string[] = [];

  try {
    const tables = new Set(
      (await db.all<Array<{ name: string }>>("SELECT name FROM sqlite_master WHERE type='table'")).map(
        (r) => r.name
      )
    );
    const older = cursor ? " AND created_at <= ?" : "";
    const olderParams = cursor ? [cursor.ts] : [];

    if (tables.has("message_queue")) {
      let where: string;
      const params: string[] = [];
      if (channel.direct) {
        const shards = view.agents.find((a) => a.name === channel.default_agent)?.shards ?? [];
        const ids = shards.length ? shards : [channel.default_agent];
        where = `agent IN (${ids.map(() => "?").join(",")}) AND COALESCE(channel_id, '0') IN ('0', '')`;
        params.push(...ids);
      } else {
        where = "channel_id = ?";
        params.push(channel.id);
        // Messages typed here before the chat mirrored a channel carry no id;
        // they belong to the home channel of their agent.
        const home = view.channels.find((c) => !c.direct);
        if (home?.id === channel.id && channel.default_agent) {
          where = `(${where} OR (channel = 'dashboard' AND COALESCE(channel_id, '0') IN ('0', '') AND agent = ?))`;
          params.push(channel.default_agent);
        }
      }
      queue = await db.all<QueueRow[]>(
        `SELECT message_id, agent, channel, channel_id, server, author, author_id, is_bot, content,
                response, created_at, processed_at, processed, discord_response_id, attachments
         FROM message_queue WHERE ${where}${older}
         ORDER BY created_at DESC, id DESC LIMIT ?`,
        ...params,
        ...olderParams,
        cap
      );
      if (queue.length === cap) floors.push(queue[queue.length - 1].created_at);
    }

    if (!channel.direct && tables.has("channel_messages")) {
      // A direct message is never part of a channel, for any account.
      mirrored = await db.all<MirrorRow[]>(
        `SELECT * FROM channel_messages WHERE channel_id = ? AND is_dm = 0${older}
         ORDER BY created_at DESC, id DESC LIMIT ?`,
        channel.id,
        ...olderParams,
        cap
      );
      if (mirrored.length === cap) floors.push(mirrored[mirrored.length - 1].created_at);

      // The rows of the queue messages on this page, whatever their own time.
      const wanted = queue.flatMap((q) => [
        q.message_id,
        `${q.message_id}#reply`,
        ...(q.discord_response_id ? [q.discord_response_id] : []),
      ]);
      for (let i = 0; i < wanted.length; i += 500) {
        const batch = wanted.slice(i, i + 500);
        const found = await db.all<MirrorRow[]>(
          `SELECT * FROM channel_messages WHERE channel_id = ? AND is_dm = 0
           AND message_id IN (${batch.map(() => "?").join(",")})`,
          channel.id,
          ...batch
        );
        for (const row of found) linked.set(row.message_id, row);
      }
    }

    if (!channel.direct && tables.has("turn_cards")) {
      cards = await db.all<Array<{ turn_id: string; state_json: string }>>(
        `SELECT turn_id, state_json FROM turn_cards WHERE channel_id = ?
         ${cursor ? "AND created_at < ?" : ""} ORDER BY created_at DESC LIMIT ?`,
        channel.id,
        ...(cursor ? [Date.parse(`${cursor.ts.replace(" ", "T")}Z`) / 1000 + 1] : []),
        cap
      );
    }
  } finally {
    await db.close();
  }

  const items: HistoryItem[] = [];
  /** channel_messages rows that already show as part of a queue message. */
  const used = new Set<string>();
  const rows = queue.filter((q) => agentOk(q.agent)).reverse();

  // Messages that were answered together share one answer.
  const answers = new Map<string, QueueRow[]>();
  for (const q of rows) {
    const key =
      q.processed === COMPLETE && q.response && q.processed_at
        ? JSON.stringify([q.agent, q.channel_id, q.response, q.processed_at])
        : q.message_id;
    answers.set(key, [...(answers.get(key) ?? []), q]);
  }

  for (const q of rows) {
    const cm = linked.get(q.message_id);
    used.add(q.message_id);
    if (SYNTHETIC_RE.test(q.message_id) || q.server === "local") continue;
    const local = parseAttachmentsColumn(q.attachments);
    const attachments = local.length ? local : cm ? mirrorAttachments(cm) : [];
    let content = cm ? cm.content : q.content;
    if (content === "(attachment)" && attachments.length) content = "";
    items.push({
      kind: "message",
      role: "user",
      content: cm?.deleted ? "" : content,
      ts: q.created_at,
      messageId: q.message_id,
      agent: view.agentOf(q.agent),
      author: cm?.author || q.author || undefined,
      authorId: cm?.author_id || q.author_id || undefined,
      isBot: Boolean(cm ? cm.is_bot : q.is_bot),
      source: (cm?.source as HistoryItem["source"]) || (q.channel === "dashboard" ? "dashboard" : "discord"),
      status: (cm?.status as SendStatus) || "sent",
      processed: q.processed,
      ...(cm ? mirrorExtras(cm) : {}),
      ...(attachments.length ? { attachments } : {}),
    });
  }

  for (const group of answers.values()) {
    const q = group[0];
    const done = q.processed >= COMPLETE;
    const endedAt = done ? q.processed_at ?? q.created_at : null;
    const cm =
      group.map((g) => linked.get(`${g.message_id}#reply`)).find(Boolean) ??
      group.map((g) => (g.discord_response_id ? linked.get(g.discord_response_id) : undefined)).find(Boolean);
    for (const g of group) {
      used.add(`${g.message_id}#reply`);
      if (g.discord_response_id) used.add(g.discord_response_id);
    }
    // While the turn runs, the queue row has the newer text.
    const content = done && cm ? cm.content : replyText(q.response);
    // A turn that said nothing shows only where the reader waits for it.
    if (done && !content && !cm && !channel.direct && q.processed === COMPLETE) continue;
    items.push({
      kind: "message",
      role: "assistant",
      content: cm?.deleted ? "" : content,
      ts: cm?.created_at ?? endedAt ?? sqlTime(Date.now() / 1000),
      messageId: `${q.message_id}#reply`,
      queueId: q.message_id,
      agent: view.agentOf(q.agent),
      isBot: true,
      source: "agent",
      processed: q.processed,
      ...(endedAt ? { turnEndedAt: endedAt } : {}),
      ...(cm ? mirrorExtras(cm) : {}),
      ...(cm ? { attachments: mirrorAttachments(cm) } : {}),
    });
  }

  for (const cm of mirrored) {
    if (used.has(cm.message_id) || (cm.agent && !agentOk(cm.agent))) continue;
    const attachments = mirrorAttachments(cm);
    // Card and question posts have no text; they show as their own items.
    if (!cm.content && !attachments.length && !cm.deleted) continue;
    items.push({
      kind: "message",
      role: cm.source === "agent" ? "assistant" : "user",
      content: cm.deleted ? "" : cm.content,
      ts: cm.created_at,
      messageId: cm.message_id,
      agent: cm.agent ? view.agentOf(cm.agent) : undefined,
      author: cm.author,
      authorId: cm.author_id,
      isBot: Boolean(cm.is_bot),
      source: (cm.source as HistoryItem["source"]) || "discord",
      status: (cm.status as SendStatus) || "sent",
      ...mirrorExtras(cm),
      ...(attachments.length ? { attachments } : {}),
    });
  }

  for (const row of cards) {
    let card: TurnCardState;
    try {
      card = JSON.parse(row.state_json) as TurnCardState;
    } catch {
      continue;
    }
    if (!agentOk(card.agent)) continue;
    items.push({
      kind: "card",
      role: "assistant",
      content: "",
      ts: sqlTime(Number(card.started_at) || 0),
      messageId: `card:${row.turn_id}`,
      agent: view.agentOf(card.agent),
      card,
    });
  }

  for (const ask of asks) {
    if (!agentOk(ask.agent)) continue;
    items.push({
      kind: "ask",
      role: "assistant",
      content: "",
      ts: sqlTime(ask.created_at),
      messageId: `ask:${ask.ask_id}`,
      agent: view.agentOf(ask.agent),
      ask,
    });
  }

  items.sort(compareItems);
  const floor = floors.sort().at(-1);
  const inPage = items.filter((item) => {
    if (floor && item.ts < floor) return false;
    if (!cursor) return true;
    const at = cursorFor(item);
    return at.ts < cursor.ts || (at.ts === cursor.ts && at.id < cursor.id);
  });
  const messages = inPage.slice(-limit);
  const hasMore = Boolean(floor) || inPage.length > messages.length;
  return { messages, hasMore, oldest: hasMore && messages[0] ? cursorFor(messages[0]) : null };
}
