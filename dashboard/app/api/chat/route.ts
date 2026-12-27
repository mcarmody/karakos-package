import { NextRequest, NextResponse } from "next/server";
import { isAuthenticated, unauthorizedResponse } from "@/lib/api";
import { enqueueForAgent } from "@/lib/agentEnqueue";
import { sanitizeAttachments } from "@/lib/chatAttachments";
import { speaker } from "@/lib/chatIdentity";
import { DIRECT_PREFIX, forbidden, unreachable, visibleChannels } from "@/lib/visibleChannels";

export async function POST(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }

  try {
    const body = await request.json();
    const { content, mentions_agent } = body;

    // Attachments (same shape the chat relay writes). Content may be empty
    // when an image is sent alone; the agent still needs a text line.
    const attachments = sanitizeAttachments(body.attachments);
    const text: string =
      typeof content === "string" && content.trim()
        ? content
        : attachments.length
          ? "(attachment)"
          : "";
    const channelId = typeof body.channel_id === "string" ? body.channel_id.trim() : "";

    if (!channelId || !text) {
      return NextResponse.json({ error: "Missing channel_id or content" }, { status: 400 });
    }

    // The browser names a channel and nothing else. Its name and its agent come
    // from the server's list; middleware cannot see the body, so this is the
    // boundary.
    const view = await visibleChannels(session);
    if (!view) return unreachable();
    const channel = view.channel(channelId);
    if (!channel || !channel.default_agent || !view.mayUseAgent(channel.default_agent)) {
      return forbidden();
    }
    const direct = channel.direct || channel.id.startsWith(DIRECT_PREFIX);
    const who = speaker(view.user, view.restricted);
    const messageId = `dash-${Date.now()}-${Math.floor(Math.random() * 65536)}`;

    const payload = {
      agent: channel.default_agent,
      channel: direct ? "dashboard" : channel.name,
      channel_id: direct ? "0" : channel.id,
      server: direct ? "dashboard" : "discord",
      author: who.name,
      author_id: who.id,
      is_bot: false,
      content: text,
      message_id: messageId,
      mirror_to_discord: !direct,
      // Sent as an ARRAY, not a string: the agent-server serialises this field
      // itself, and a pre-stringified value would be double-encoded.
      ...(attachments.length ? { attachments } : {}),
      // Steering-interrupt gate. Default true preserves prior behavior for any
      // caller that doesn't send the field; the page sends it explicitly
      // based on the confirm-to-interrupt modal.
      mentions_agent: typeof mentions_agent === "boolean" ? mentions_agent : true,
    };

    // Sent through the agent-server (lib/agentEnqueue.ts).
    const { status, body: data } = await enqueueForAgent(payload);
    if (status !== 200) {
      return NextResponse.json(data, { status: status || 502 });
    }
    return NextResponse.json({ ...data, message_id: messageId });
  } catch {
    return NextResponse.json({ error: "Failed to send message" }, { status: 500 });
  }
}
