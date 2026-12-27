import { NextRequest, NextResponse } from "next/server";
import { agentFetch, isAuthenticated, unauthorizedResponse } from "@/lib/api";
import { forbidden, unreachable, visibleChannels } from "@/lib/visibleChannels";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  const channelId = (request.nextUrl.searchParams.get("channel_id") || "").trim();
  if (!channelId) {
    return NextResponse.json({ error: "Missing channel_id" }, { status: 400 });
  }
  const view = await visibleChannels(session);
  if (!view) return unreachable();
  const channel = view.channel(channelId);
  if (!channel) return forbidden();
  // A direct conversation has no card: cards belong to Discord channels.
  if (channel.direct) return NextResponse.json({ card: null });

  try {
    const res = await agentFetch(`/chat/turn-card?channel_id=${encodeURIComponent(channelId)}`);
    if (!res.ok) return NextResponse.json({ card: null });
    const card = (await res.json())?.card ?? null;
    if (card && !view.mayUseAgent(String(card.agent ?? ""))) {
      return NextResponse.json({ card: null });
    }
    return NextResponse.json({ card });
  } catch {
    return unreachable();
  }
}
