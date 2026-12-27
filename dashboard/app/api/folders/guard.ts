import { NextRequest, NextResponse } from "next/server";
import { isAuthenticated, sessionUser, unauthorizedResponse } from "@/lib/api";
import { canAccessPath, permissionsFor } from "@/lib/permissions";
import { sameOrigin } from "@/lib/sameOrigin";

/**
 * The gate of /api/folders/*: 401 without a session, 403 for an account that may not open Settings
 * (it sees no folder name and no number). Returns a response to send, or null to carry on.
 */
export function foldersGuard(request: NextRequest): Response | null {
  const session = request.cookies.get("karakos_session")?.value || "";
  if (!isAuthenticated(session)) return unauthorizedResponse();
  if (!canAccessPath(permissionsFor(sessionUser(session)), "/settings")) {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }
  return null;
}

/** A changing route: the same gate, then the check against requests from other sites. */
export function foldersWriteGuard(request: NextRequest): Response | null {
  const denied = foldersGuard(request);
  if (denied) return denied;
  if (!sameOrigin(request)) return NextResponse.json({ error: "Bad origin" }, { status: 403 });
  return null;
}

/** An agentFetch init that posts `body` as JSON. */
export const json = (body: unknown): RequestInit => ({ headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

/** Pass the agent server's answer on: its 404 and 409 keep their status, anything else that fails is a 502. */
export async function forward(answer: Promise<Response>): Promise<NextResponse> {
  const headers = { "Cache-Control": "no-store" };
  try {
    const res = await answer;
    if (res.ok) return NextResponse.json(await res.json(), { headers });
    if (res.status === 404 || res.status === 409) {
      return NextResponse.json(
        { error: "That is no longer there. The page shows how it is now." },
        { status: res.status, headers },
      );
    }
  } catch {
    // fall through
  }
  return NextResponse.json({ error: "agent-server unavailable" }, { status: 502, headers });
}
