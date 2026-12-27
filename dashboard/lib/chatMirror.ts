/**
 * Shared types and pure helpers for the Discord-mirrored dashboard chat.
 */

export const ALLOWED_DISCORD_CDN_HOSTS = new Set([
  "cdn.discordapp.com",
  "media.discordapp.net",
]);

export interface ChatReaction {
  emoji: string;
  count: number;
}

export interface ChatAttachmentMeta {
  id?: string;
  filename: string;
  size: number;
  content_type: string;
  url: string;
  local_path?: string;
}

export interface ChannelInfo {
  name: string;
  id: string;
  default_agent: string;
  description?: string;
  is_private?: boolean;
  missing_manage_webhooks?: boolean;
}

export interface TurnCardItem {
  text: string;
  status: "pending" | "active" | "done" | "failed";
  detail?: string;
  note?: string;
  started_at?: number | null;
  ended_at?: number | null;
}

export interface TurnCardState {
  turn_id: string;
  agent: string;
  channel_id: string;
  status: "working" | "waiting" | "done" | "partial" | "stopped" | "asked";
  title: string;
  items: TurnCardItem[];
  last_step?: string;
  step_count?: number;
  started_at: number;
  ended_at?: number | null;
  asked_at?: number | null;
  question?: string;
  stopped_by?: string;
  stop_reason?: string;
  ask_question?: string | null;
  message_id?: string | null;
}

export interface HistoryCursor {
  ts: string;
  id: string;
}

export function encodeCursor(cursor: HistoryCursor): string {
  return Buffer.from(JSON.stringify(cursor), "utf8").toString("base64url");
}

export function decodeCursor(raw: string | null | undefined): HistoryCursor | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(Buffer.from(raw, "base64url").toString("utf8"));
    if (
      parsed &&
      typeof parsed === "object" &&
      typeof parsed.ts === "string" &&
      typeof parsed.id === "string"
    ) {
      return { ts: parsed.ts, id: parsed.id };
    }
  } catch {
    // malformed cursor ignored
  }
  return null;
}

/** Strict HTTPS + Discord CDN hostname check (prevents SSRF / open proxy). */
export function isAllowedDiscordCdnUrl(raw: string): boolean {
  if (!raw || typeof raw !== "string") return false;
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return false;
  }
  if (parsed.protocol !== "https:") return false;
  if (parsed.username || parsed.password) return false;
  const host = parsed.hostname.toLowerCase();
  return ALLOWED_DISCORD_CDN_HOSTS.has(host);
}

/** Format a short duration matching lib/turn_card.py: '40 s', '2 min', '1 h 5 min'. */
export function formatCardDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return "";
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rem = m % 60;
  return rem === 0 ? `${h} h` : `${h} h ${rem} min`;
}

/** Stable comparison of two SQLite UTC timestamps + message IDs (ascending). */
export function compareMsgKeys(
  a: { ts: string; messageId: string },
  b: { ts: string; messageId: string }
): number {
  const normA = a.ts.replace("T", " ").replace(/Z$/, "");
  const normB = b.ts.replace("T", " ").replace(/Z$/, "");
  if (normA < normB) return -1;
  if (normA > normB) return 1;
  if (a.messageId < b.messageId) return -1;
  if (a.messageId > b.messageId) return 1;
  return 0;
}

/** Safe day-line label matching round-two design. */
export function dayLabel(ts: string, now = new Date()): string {
  const iso = ts.includes("T") ? ts : `${ts.replace(" ", "T")}Z`;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const sameDay = (a: Date, b: Date) =>
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate();
  if (sameDay(d, now)) return "Today";
  const y = new Date(now);
  y.setDate(now.getDate() - 1);
  if (sameDay(d, y)) return "Yesterday";
  return d.toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
}

/** Normalize UTC SQLite timestamp to Date. */
export function parseUtcTs(ts: string): Date {
  if (!ts) return new Date(NaN);
  const iso = ts.includes("T") ? ts : `${ts.replace(" ", "T")}Z`;
  return new Date(iso);
}

/** Time label matching design: "8:12 pm". */
export function formatTimeLabel(ts: string): string {
  const d = parseUtcTs(ts);
  if (Number.isNaN(d.getTime())) return "";
  let h = d.getHours();
  const m = d.getMinutes();
  const ampm = h >= 12 ? "pm" : "am";
  h = h % 12 || 12;
  return `${h}:${String(m).padStart(2, "0")} ${ampm}`;
}
