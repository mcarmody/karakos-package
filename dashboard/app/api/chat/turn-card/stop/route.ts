import { NextRequest, NextResponse } from "next/server";
import { agentFetch, isAuthenticated, unauthorizedResponse } from "@/lib/api";
import { forbidden, unreachable, visibleChannels } from "@/lib/visibleChannels";

export async function POST(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }

  let turnId = "";
  try {
    turnId = String((await request.json())?.turn_id || "").trim();
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 });
  }
  if (!turnId) {
    return NextResponse.json({ error: "Missing turn_id" }, { status: 400 });
  }

  const view = await visibleChannels(session);
  if (!view) return unreachable();

  try {
    // Whose turn it is, and where, is the server's answer, not the browser's.
    const found = await agentFetch(`/chat/turn-card?turn_id=${encodeURIComponent(turnId)}`);
    if (found.status === 404) {
      return view.restricted ? forbidden() : NextResponse.json({ outcome: "ended", stopped: false });
    }
    if (!found.ok) return unreachable();
    const turn = (await found.json()) as { agent?: string; channel_id?: string };
    if (!view.channel(String(turn.channel_id ?? "")) || !view.mayUseAgent(String(turn.agent ?? ""))) {
      return forbidden();
    }
    const res = await agentFetch("/turn-card/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        turn_id: turnId,
        user_name: view.user || process.env.OWNER_NAME || "Owner",
      }),
    });
    const data = await res.json().catch(() => ({ outcome: "ended", stopped: false }));
    return NextResponse.json(data, { status: res.ok ? 200 : res.status });
  } catch {
    return unreachable();
  }
}
