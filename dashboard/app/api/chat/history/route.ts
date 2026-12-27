import { NextRequest, NextResponse } from "next/server";
import { agentFetch, isAuthenticated, unauthorizedResponse } from "@/lib/api";
import { loadHistory } from "@/lib/chatHistory";
import type { OpenAsk } from "@/lib/chatItems";
import { decodeCursor, encodeCursor } from "@/lib/chatMirror";
import { forbidden, unreachable, visibleChannels } from "@/lib/visibleChannels";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  const url = request.nextUrl;
  const channelId = (url.searchParams.get("channel_id") || "").trim();
  const rawLimit = parseInt(url.searchParams.get("limit") || "50", 10);
  const limit = Math.max(1, Math.min(Number.isFinite(rawLimit) ? rawLimit : 50, 100));
  const cursor = decodeCursor(url.searchParams.get("cursor"));
  if (!channelId) {
    return NextResponse.json({ error: "Missing channel_id" }, { status: 400 });
  }

  const view = await visibleChannels(session);
  if (!view) return unreachable();
  const channel = view.channel(channelId);
  if (!channel) return forbidden();

  // Open questions belong to the newest page only.
  let asks: OpenAsk[] = [];
  if (!cursor && !channel.direct) {
    try {
      const res = await agentFetch(`/chat/asks?channel_id=${encodeURIComponent(channelId)}`);
      if (res.ok) asks = (await res.json()).asks ?? [];
    } catch {
      // the history still stands without them
    }
  }

  try {
    const page = await loadHistory(view, channel, { limit, cursor, asks });
    return NextResponse.json({
      messages: page.messages,
      hasMore: page.hasMore,
      nextCursor: page.oldest ? encodeCursor(page.oldest) : null,
    });
  } catch (error) {
    return NextResponse.json(
      { error: `Failed to load history: ${error instanceof Error ? error.message : "unknown"}` },
      { status: 500 }
    );
  }
}
