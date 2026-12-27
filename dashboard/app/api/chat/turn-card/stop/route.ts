import { NextRequest, NextResponse } from "next/server";
import { agentFetch, isAuthenticated, sessionUser, unauthorizedResponse } from "@/lib/api";
import { agentAllowed, permissionsFor } from "@/lib/permissions";

export async function POST(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  const user = sessionUser(session);
  const perms = permissionsFor(user);

  let body: { turn_id?: string; agent?: string } = {};
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 });
  }
  const turnId = String(body.turn_id || "").trim();
  const agent = String(body.agent || "").trim();
  if (!turnId) {
    return NextResponse.json({ error: "Missing turn_id" }, { status: 400 });
  }
  if (agent && !agentAllowed(perms, agent)) {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }

  try {
    const res = await agentFetch("/turn-card/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        turn_id: turnId,
        user_name: user || process.env.OWNER_NAME || "Owner",
      }),
    });
    const data = await res.json().catch(() => ({ outcome: "ended", stopped: false }));
    return NextResponse.json(data, { status: res.ok ? 200 : res.status });
  } catch {
    return NextResponse.json({ error: "Unavailable" }, { status: 503 });
  }
}
