import { NextRequest, NextResponse } from "next/server";
import { isAuthenticated, sessionUser, unauthorizedResponse } from "@/lib/api";
import { agentAllowed, permissionsFor } from "@/lib/permissions";
import { AGENT_SERVER_DB } from "@/lib/db";
import { isPassResponse, parseAttachmentsColumn, type ChatAttachment } from "@/lib/chatAttachments";
import {
  compareMsgKeys,
  decodeCursor,
  encodeCursor,
  type ChatReaction,
} from "@/lib/chatMirror";

// Terminal statuses, mirroring bin/agent-server.py: 2 complete,
// 3 crashed, 4 skipped. 0/1 are queued/in-progress — still running.
const STATUS_COMPLETE = 2;

function turnEndedAt(row: {
  created_at: string;
  posted_at: string | null;
  processed: number;
}): string | null {
  if (row.processed < STATUS_COMPLETE) return null;
  return row.posted_at ?? row.created_at;
}

function parseReactions(raw: string | null | undefined): ChatReaction[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((r) => r && typeof r.emoji === "string" && Number(r.count) > 0)
      .map((r) => ({ emoji: String(r.emoji), count: Number(r.count) }));
  } catch {
    return [];
  }
}

function parseMirrorAttachments(
  raw: string | null | undefined,
  messageId: string,
  channelId: string
): ChatAttachment[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((a) => a && typeof a === "object")
      .map((a) => {
        const rec = a as Record<string, unknown>;
        const localPath = typeof rec.local_path === "string" ? rec.local_path : "";
        const attId = typeof rec.id === "string" ? rec.id : "";
        const filename = String(rec.filename || "file");
        const contentType = String(rec.content_type || "application/octet-stream");
        const size = Number(rec.size) || 0;
        let url = "";
        if (localPath) {
          url = `/api/chat/attachment?path=${encodeURIComponent(localPath)}`;
        } else {
          const qs = new URLSearchParams({ message_id: messageId });
          if (attId) qs.set("attachment_id", attId);
          if (channelId && channelId !== "0") qs.set("channel_id", channelId);
          url = `/api/chat/file?${qs.toString()}`;
        }
        return {
          filename,
          size,
          content_type: contentType,
          url,
          local_path: localPath,
          ...(attId ? { id: attId } : {}),
        } as ChatAttachment;
      });
  } catch {
    return [];
  }
}

interface OutMessage {
  role: "user" | "assistant";
  content: string;
  ts: string;
  messageId: string;
  processed?: number;
  turnEndedAt?: string;
  attachments?: ChatAttachment[];
  author?: string;
  authorId?: string;
  isBot?: boolean;
  source?: "discord" | "dashboard" | "agent";
  channel?: string;
  channelId?: string;
  status?: "sent" | "pending_discord" | "failed";
  replyToId?: string;
  replyToAuthor?: string;
  replyToPreview?: string;
  reactions?: ChatReaction[];
  editedAt?: string;
  deleted?: boolean;
}

interface QueueRow {
  message_id: string;
  agent: string;
  channel: string;
  channel_id?: string | null;
  author?: string | null;
  author_id?: string | null;
  is_bot?: number | null;
  content: string;
  response: string | null;
  created_at: string;
  posted_at: string | null;
  processed: number;
  attachments?: string | null;
}

interface ChannelMsgRow {
  message_id: string;
  channel_id: string;
  channel_name: string;
  agent: string | null;
  author: string;
  author_id: string;
  is_bot: number;
  content: string;
  reply_to_id: string | null;
  reply_to_author: string | null;
  reply_to_preview: string | null;
  attachments: string | null;
  reactions: string | null;
  source: string;
  status: string;
  edited_at: string | null;
  deleted: number;
  is_dm: number;
  is_private: number;
  created_at: string;
}

export async function GET(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }

  const url = request.nextUrl;
  const agent = (url.searchParams.get("agent") || "").trim();
  const channel = (url.searchParams.get("channel") || "").trim();
  const channelId = (url.searchParams.get("channel_id") || "").trim();
  const rawLimit = parseInt(url.searchParams.get("limit") || "50", 10);
  const limit = Math.max(1, Math.min(Number.isFinite(rawLimit) ? rawLimit : 50, 100));
  const cursor = decodeCursor(url.searchParams.get("cursor"));

  if (!agent && !channel && !channelId) {
    return NextResponse.json({ error: "Missing agent or channel" }, { status: 400 });
  }

  const perms = permissionsFor(sessionUser(session));
  const restricted = perms.agents !== "*";
  if (agent && !agentAllowed(perms, agent)) {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }

  try {
    const sqlite3 = await import("sqlite3").then((m) => m.default);
    const { open } = await import("sqlite");
    const db = await open({ filename: AGENT_SERVER_DB, driver: sqlite3.Database });

    const tables = new Set(
      (
        await db.all<Array<{ name: string }>>(
          "SELECT name FROM sqlite_master WHERE type='table'"
        )
      ).map((r) => r.name)
    );
    const mqCols = tables.has("message_queue")
      ? new Set(
          (await db.all<Array<{ name: string }>>("PRAGMA table_info(message_queue)")).map(
            (r) => r.name
          )
        )
      : new Set<string>();

    const isGeneral =
      !channel || channel === "general" || channel === "#general";
    const matchChanName = channel.replace(/^#/, "");

    const combined: OutMessage[] = [];
    const seenIds = new Set<string>();

    const cmByMsgId = new Map<string, ChannelMsgRow>();
    if (tables.has("channel_messages")) {
      const clauses: string[] = [];
      const params: Array<string | number> = [];

      if (channelId) {
        clauses.push("(channel_id = ?)");
        params.push(channelId);
      } else if (channel) {
        clauses.push("(channel_name = ?)");
        params.push(matchChanName);
      }
      if (agent) {
        clauses.push("(agent = ? OR agent IS NULL OR agent = '')");
        params.push(agent);
      }
      if (restricted) {
        clauses.push("is_dm = 0 AND is_private = 0");
      }
      if (cursor) {
        clauses.push("(created_at < ? OR (created_at = ? AND message_id < ?))");
        params.push(cursor.ts, cursor.ts, cursor.id);
      }

      const where = clauses.length ? `WHERE ${clauses.join(" AND ")}` : "";
      const cmRows = await db.all<ChannelMsgRow[]>(
        `SELECT message_id, channel_id, channel_name, agent, author, author_id, is_bot,
                content, reply_to_id, reply_to_author, reply_to_preview,
                attachments, reactions, source, status, edited_at, deleted,
                is_dm, is_private, created_at
         FROM channel_messages
         ${where}
         ORDER BY created_at DESC, message_id DESC
         LIMIT ?`,
        ...params,
        limit * 2
      );

      for (const r of cmRows) {
        if (restricted && (r.is_dm || r.is_private)) continue;
        if (restricted && r.agent && !agentAllowed(perms, r.agent)) continue;
        cmByMsgId.set(r.message_id, r);
      }
    }

    let qRows: QueueRow[] = [];
    if (tables.has("message_queue")) {
      const hasChannelId = mqCols.has("channel_id");
      const hasAuthor = mqCols.has("author");
      const hasAuthorId = mqCols.has("author_id");
      const hasIsBot = mqCols.has("is_bot");
      const hasAttachments = mqCols.has("attachments");

      const selectCols = [
        "message_id",
        "agent",
        "channel",
        hasChannelId ? "channel_id" : "NULL AS channel_id",
        hasAuthor ? "author" : "NULL AS author",
        hasAuthorId ? "author_id" : "NULL AS author_id",
        hasIsBot ? "is_bot" : "0 AS is_bot",
        "content",
        "response",
        "created_at",
        "posted_at",
        "processed",
        hasAttachments ? "attachments" : "NULL AS attachments",
      ].join(", ");

      const clauses: string[] = [];
      const params: Array<string | number> = [];

      if (agent) {
        clauses.push("agent = ?");
        params.push(agent);
      }
      if (channelId) {
        if (isGeneral) {
          clauses.push(
            hasChannelId
              ? "(channel_id = ? OR channel = 'dashboard' OR channel = 'general')"
              : "(channel = 'dashboard' OR channel = 'general')"
          );
          if (hasChannelId) params.push(channelId);
        } else {
          clauses.push(hasChannelId ? "(channel_id = ? OR channel = ?)" : "channel = ?");
          if (hasChannelId) params.push(channelId);
          params.push(matchChanName);
        }
      } else if (channel) {
        if (isGeneral) {
          clauses.push("(channel = 'general' OR channel = 'dashboard')");
        } else {
          clauses.push("channel = ?");
          params.push(matchChanName);
        }
      }
      if (cursor) {
        clauses.push("(created_at < ? OR (created_at = ? AND message_id < ?))");
        params.push(cursor.ts, cursor.ts, cursor.id);
      }

      const where = clauses.length ? `WHERE ${clauses.join(" AND ")}` : "";
      qRows = await db.all<QueueRow[]>(
        `SELECT ${selectCols}
         FROM message_queue
         ${where}
         ORDER BY created_at DESC, message_id DESC
         LIMIT ?`,
        ...params,
        limit * 2
      );
    }

    await db.close();

    for (const row of qRows) {
      if (restricted && !agentAllowed(perms, row.agent || "")) continue;
      const cm = cmByMsgId.get(row.message_id);
      if (cm) cmByMsgId.delete(row.message_id);
      const localAtts = parseAttachmentsColumn(row.attachments);
      const cmAtts = cm
        ? parseMirrorAttachments(cm.attachments, cm.message_id, cm.channel_id)
        : [];
      const atts = localAtts.length ? localAtts : cmAtts;
      const rx = cm ? parseReactions(cm.reactions) : [];
      const effectiveChannel =
        row.channel === "dashboard" ? "general" : row.channel || cm?.channel_name || "general";

      if (row.content && !seenIds.has(row.message_id)) {
        seenIds.add(row.message_id);
        combined.push({
          role: "user",
          content: cm?.deleted ? "" : cm?.content ?? row.content,
          ts: row.created_at,
          messageId: row.message_id,
          author: cm?.author || row.author || undefined,
          authorId: cm?.author_id || row.author_id || undefined,
          isBot: Boolean(cm ? cm.is_bot : row.is_bot),
          source:
            (cm?.source as "discord" | "dashboard" | "agent") ||
            (row.channel === "dashboard" ? "dashboard" : "discord"),
          channel: effectiveChannel,
          channelId: cm?.channel_id || row.channel_id || undefined,
          status: (cm?.status as "sent" | "pending_discord" | "failed") || "sent",
          ...(cm?.reply_to_id ? { replyToId: cm.reply_to_id } : {}),
          ...(cm?.reply_to_author ? { replyToAuthor: cm.reply_to_author } : {}),
          ...(cm?.reply_to_preview ? { replyToPreview: cm.reply_to_preview } : {}),
          ...(rx.length ? { reactions: rx } : {}),
          ...(cm?.edited_at ? { editedAt: cm.edited_at } : {}),
          ...(cm?.deleted ? { deleted: true } : {}),
          ...(atts.length ? { attachments: atts } : {}),
        });
      }

      if (row.processed >= 1) {
        const replyId = `${row.message_id}#reply`;
        if (!seenIds.has(replyId)) {
          seenIds.add(replyId);
          const endedAt = turnEndedAt(row);
          combined.push({
            role: "assistant",
            content: isPassResponse(row.response) ? "" : row.response ?? "",
            ts: row.created_at,
            messageId: row.message_id,
            processed: row.processed,
            ...(endedAt ? { turnEndedAt: endedAt } : {}),
            source: "agent",
            isBot: true,
            channel: effectiveChannel,
            channelId: cm?.channel_id || row.channel_id || undefined,
          });
        }
      }
    }

    for (const cm of cmByMsgId.values()) {
      if (seenIds.has(cm.message_id)) continue;
      seenIds.add(cm.message_id);
      const atts = parseMirrorAttachments(cm.attachments, cm.message_id, cm.channel_id);
      const rx = parseReactions(cm.reactions);
      combined.push({
        role: cm.source === "agent" ? "assistant" : "user",
        content: cm.deleted ? "" : cm.content,
        ts: cm.created_at,
        messageId: cm.message_id,
        author: cm.author,
        authorId: cm.author_id,
        isBot: Boolean(cm.is_bot),
        source: (cm.source as "discord" | "dashboard" | "agent") || "discord",
        channel: cm.channel_name,
        channelId: cm.channel_id,
        status: (cm.status as "sent" | "pending_discord" | "failed") || "sent",
        ...(cm.reply_to_id ? { replyToId: cm.reply_to_id } : {}),
        ...(cm.reply_to_author ? { replyToAuthor: cm.reply_to_author } : {}),
        ...(cm.reply_to_preview ? { replyToPreview: cm.reply_to_preview } : {}),
        ...(rx.length ? { reactions: rx } : {}),
        ...(cm.edited_at ? { editedAt: cm.edited_at } : {}),
        ...(cm.deleted ? { deleted: true } : {}),
        ...(atts.length ? { attachments: atts } : {}),
      });
    }

    combined.sort((a, b) => {
      const cmp = compareMsgKeys(a, b);
      if (cmp !== 0) return cmp;
      if (a.role === b.role) return 0;
      return a.role === "user" ? -1 : 1;
    });

    const filtered = cursor
      ? combined.filter((m) => compareMsgKeys(m, { ts: cursor.ts, messageId: cursor.id }) < 0)
      : combined;

    const hasMore = filtered.length > limit;
    const page = hasMore ? filtered.slice(filtered.length - limit) : filtered;
    const oldest = page[0];
    const nextCursor =
      hasMore && oldest
        ? encodeCursor({ ts: oldest.ts, id: oldest.messageId })
        : null;

    return NextResponse.json({
      messages: page,
      hasMore,
      nextCursor,
    });
  } catch (error) {
    return NextResponse.json(
      { error: `Failed to load history: ${error instanceof Error ? error.message : "unknown"}` },
      { status: 500 }
    );
  }
}
