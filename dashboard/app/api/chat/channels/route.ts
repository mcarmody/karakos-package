import { NextRequest, NextResponse } from "next/server";
import { isAuthenticated, unauthorizedResponse } from "@/lib/api";
import { speaker } from "@/lib/chatIdentity";
import { unreachable, visibleChannels } from "@/lib/visibleChannels";

export const dynamic = "force-dynamic";

/** The channels and agents this account may see, with their live state. */
export async function GET(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  const view = await visibleChannels(session);
  if (!view) return unreachable();
  return NextResponse.json({
    me: speaker(view.user, view.restricted),
    channels: view.channels,
    agents: view.agents,
    discord_outage_since: view.discord_outage_since,
    webhook_missing_perm_message: view.webhook_missing_perm_message,
  });
}
