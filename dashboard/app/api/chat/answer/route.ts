import { NextRequest, NextResponse } from "next/server";
import { agentFetch, isAuthenticated, unauthorizedResponse } from "@/lib/api";
import { speaker } from "@/lib/chatIdentity";
import { forbidden, unreachable, visibleChannels } from "@/lib/visibleChannels";

/** Answer an open question: one of its buttons, or words of one's own. */
export async function POST(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  let body: { channel_id?: string; ask_id?: string; index?: number; text?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 });
  }
  const channelId = String(body.channel_id || "").trim();
  const askId = String(body.ask_id || "").trim();
  if (!channelId || !askId) {
    return NextResponse.json({ error: "Missing channel_id or ask_id" }, { status: 400 });
  }
  const view = await visibleChannels(session);
  if (!view) return unreachable();
  if (!view.channel(channelId)) return forbidden();

  const who = speaker(view.user, view.restricted);
  try {
    const res = await agentFetch("/chat/answer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        channel_id: channelId,
        ask_id: askId,
        ...(typeof body.index === "number" ? { index: body.index } : {}),
        ...(typeof body.text === "string" && body.text.trim() ? { text: body.text } : {}),
        owner: !view.restricted,
        user_id: who.id,
        user_name: who.name,
      }),
    });
    const data = await res.json().catch(() => ({ error: "Failed" }));
    return NextResponse.json(data, { status: res.status });
  } catch {
    return unreachable();
  }
}
