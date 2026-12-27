import { NextRequest, NextResponse } from "next/server";
import { agentFetch, isAuthenticated, sessionUser, unauthorizedResponse } from "@/lib/api";
import { agentAllowed, permissionsFor } from "@/lib/permissions";
import type { ChannelInfo } from "@/lib/chatMirror";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  const perms = permissionsFor(sessionUser(session));

  try {
    const res = await agentFetch("/chat/channels");
    if (!res.ok) {
      return NextResponse.json(
        { channels: [], discord_outage_since: null, webhook_missing_perm_message: "" },
        { status: 200 }
      );
    }
    const data = (await res.json()) as {
      channels?: ChannelInfo[];
      discord_outage_since?: number | null;
      webhook_missing_perm_message?: string;
    };
    const all = Array.isArray(data.channels) ? data.channels : [];
    const restricted = perms.agents !== "*";
    const visible = all.filter((ch) => {
      if (restricted && ch.is_private) return false;
      return agentAllowed(perms, ch.default_agent || "");
    });
    return NextResponse.json({
      channels: visible,
      discord_outage_since: data.discord_outage_since ?? null,
      webhook_missing_perm_message: data.webhook_missing_perm_message || "",
    });
  } catch {
    return NextResponse.json(
      { channels: [], discord_outage_since: null, webhook_missing_perm_message: "" },
      { status: 200 }
    );
  }
}
