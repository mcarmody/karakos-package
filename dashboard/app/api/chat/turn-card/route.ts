import { NextRequest, NextResponse } from "next/server";
import { agentFetch, isAuthenticated, sessionUser, unauthorizedResponse } from "@/lib/api";
import { agentAllowed, permissionsFor } from "@/lib/permissions";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  const perms = permissionsFor(sessionUser(session));
  const agent = (request.nextUrl.searchParams.get("agent") || "").trim();
  const channelId = (request.nextUrl.searchParams.get("channel_id") || "").trim();

  if (agent && !agentAllowed(perms, agent)) {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }

  const qs = new URLSearchParams();
  if (agent) qs.set("agent", agent);
  if (channelId) qs.set("channel_id", channelId);

  try {
    const res = await agentFetch(`/chat/turn-card?${qs.toString()}`);
    if (!res.ok) {
      return NextResponse.json({ card: null }, { status: 200 });
    }
    const data = await res.json();
    const card = data?.card ?? null;
    if (card && card.agent && !agentAllowed(perms, String(card.agent))) {
      return NextResponse.json({ card: null }, { status: 200 });
    }
    return NextResponse.json({ card });
  } catch {
    return NextResponse.json({ card: null }, { status: 200 });
  }
}
