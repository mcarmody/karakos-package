import { NextRequest, NextResponse } from "next/server";
import { agentFetch, isAuthenticated, unauthorizedResponse } from "@/lib/api";
import { forbidden, unreachable, visibleChannels } from "@/lib/visibleChannels";

/** "Try again" on a message Discord would not take. */
export async function POST(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  let body: { channel_id?: string; message_id?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 });
  }
  const channelId = String(body.channel_id || "").trim();
  const messageId = String(body.message_id || "").trim();
  if (!channelId || !messageId) {
    return NextResponse.json({ error: "Missing channel_id or message_id" }, { status: 400 });
  }
  const view = await visibleChannels(session);
  if (!view) return unreachable();
  if (!view.channel(channelId)) return forbidden();

  try {
    const res = await agentFetch("/chat/retry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ channel_id: channelId, message_id: messageId }),
    });
    const data = await res.json().catch(() => ({ error: "Failed" }));
    return NextResponse.json(data, { status: res.status });
  } catch {
    return unreachable();
  }
}
