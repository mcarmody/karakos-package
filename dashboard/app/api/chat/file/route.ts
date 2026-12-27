import { NextRequest, NextResponse } from "next/server";
import { agentFetch, isAuthenticated, sessionUser, unauthorizedResponse } from "@/lib/api";
import { agentAllowed, permissionsFor } from "@/lib/permissions";
import { isAllowedDiscordCdnUrl } from "@/lib/chatMirror";

export const dynamic = "force-dynamic";

const INLINE_IMAGE_TYPES = new Set([
  "image/png",
  "image/jpeg",
  "image/gif",
  "image/webp",
  "image/heic",
]);

/**
 * Proxies a Discord attachment for a message in our own history only.
 *
 * Security invariants:
 * - Requires an authenticated dashboard session.
 * - Checks per-account agent permissions and blocks DMs / private channels for
 *   restricted accounts.
 * - Asks the agent-server to resolve a fresh URL from Discord using the bot
 *   token for a message_id that exists in our history (`channel_messages` or
 *   `message_queue`). Never accepts a raw URL from the browser.
 * - Validates the returned URL is HTTPS on cdn.discordapp.com or
 *   media.discordapp.net, and refuses redirects to any other host.
 */
export async function GET(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  const perms = permissionsFor(sessionUser(session));
  const restricted = perms.agents !== "*";

  const messageId = (request.nextUrl.searchParams.get("message_id") || "").trim();
  const attachmentId = (request.nextUrl.searchParams.get("attachment_id") || "").trim();
  const channelId = (request.nextUrl.searchParams.get("channel_id") || "").trim();

  if (!messageId) {
    return NextResponse.json({ error: "Missing message_id" }, { status: 400 });
  }
  // Reject any attempt to pass a URL directly as a parameter.
  if (request.nextUrl.searchParams.has("url") || messageId.includes("://")) {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }

  const qs = new URLSearchParams({ message_id: messageId });
  if (attachmentId) qs.set("attachment_id", attachmentId);
  if (channelId) qs.set("channel_id", channelId);

  let lookupRes: Response;
  try {
    lookupRes = await agentFetch(`/chat/attachment-url?${qs.toString()}`);
  } catch {
    return NextResponse.json({ error: "Unavailable" }, { status: 503 });
  }
  if (!lookupRes.ok) {
    return NextResponse.json(
      { error: lookupRes.status === 403 ? "Forbidden" : "Not found" },
      { status: lookupRes.status === 403 ? 403 : 404 }
    );
  }

  const meta = (await lookupRes.json()) as {
    url?: string;
    filename?: string;
    content_type?: string;
    agent?: string;
    is_dm?: boolean;
    is_private?: boolean;
  };

  if (restricted && (meta.is_dm || meta.is_private)) {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }
  if (meta.agent && !agentAllowed(perms, meta.agent)) {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }

  const freshUrl = String(meta.url || "");
  if (!isAllowedDiscordCdnUrl(freshUrl)) {
    return NextResponse.json({ error: "Disallowed host" }, { status: 403 });
  }

  let upstream: Response;
  try {
    upstream = await fetch(freshUrl, { redirect: "manual" });
  } catch {
    return NextResponse.json({ error: "Upstream unavailable" }, { status: 502 });
  }

  if (upstream.status >= 300 && upstream.status < 400) {
    return NextResponse.json({ error: "Disallowed redirect" }, { status: 403 });
  }
  if (!upstream.ok) {
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  }

  const rawType = String(meta.content_type || upstream.headers.get("content-type") || "application/octet-stream")
    .split(";")[0]
    .trim()
    .toLowerCase();
  const safeType = rawType === "image/svg+xml" ? "application/octet-stream" : rawType;
  const inline = INLINE_IMAGE_TYPES.has(safeType);
  const safeName = String(meta.filename || "file").replace(/["\\\r\n]/g, "_").slice(0, 120);
  const bytes = await upstream.arrayBuffer();

  return new Response(bytes, {
    status: 200,
    headers: {
      "Content-Type": safeType,
      "Content-Disposition": `${inline ? "inline" : "attachment"}; filename="${safeName}"`,
      "X-Content-Type-Options": "nosniff",
      "Cache-Control": "private, max-age=300",
    },
  });
}
