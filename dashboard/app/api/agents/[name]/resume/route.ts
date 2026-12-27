import { NextRequest, NextResponse } from "next/server";
import {
  agentFetch,
  AGENT_NAME_RE,
  invalidAgentNameResponse,
  isAuthenticated,
  sessionUser,
  unauthorizedResponse,
} from "@/lib/api";
import { agentAllowed, permissionsFor } from "@/lib/permissions";

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ name: string }> }
) {
  const { name } = await params;
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  if (!AGENT_NAME_RE.test(name)) {
    return invalidAgentNameResponse();
  }
  const user = sessionUser(session);
  if (!agentAllowed(permissionsFor(user), name)) {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }

  try {
    const response = await agentFetch(`/agents/${name}/resume`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ by: user }),
    });
    const data = await response.json().catch(() => ({}));
    return NextResponse.json(data, { status: response.status });
  } catch {
    return NextResponse.json({ error: "Failed to resume agent" }, { status: 503 });
  }
}
