import { NextRequest, NextResponse } from "next/server";
import { isAuthenticated, sessionUser, unauthorizedResponse } from "@/lib/api";
import { permissionsFor } from "@/lib/permissions";
import { listSecrets, saveSecret } from "@/lib/secretsDropbox";

export const dynamic = "force-dynamic";

/**
 * Credential drop box. GET lists names + times + notes; POST writes one
 * secret. Neither ever returns a value.
 *
 * Auth: signed session cookie, unrestricted account only. Writes also require
 * a same-origin request.
 */
function gate(request: NextRequest): { user: string } | Response {
  const session = request.cookies.get("karakos_session")?.value;
  if (!isAuthenticated(session)) return unauthorizedResponse();
  const user = sessionUser(session);
  if (!user) return unauthorizedResponse();
  const perms = permissionsFor(user);
  if (perms.pages !== "*" || perms.agents !== "*") {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }
  return { user };
}

function sameOrigin(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  if (!origin) return false;
  try {
    const host = request.headers.get("x-forwarded-host") || request.headers.get("host");
    return !!host && new URL(origin).host === host;
  } catch {
    return false;
  }
}

export async function GET(request: NextRequest) {
  const g = gate(request);
  if (g instanceof Response) return g;
  return NextResponse.json({ secrets: listSecrets() }, { headers: { "Cache-Control": "no-store" } });
}

export async function POST(request: NextRequest) {
  const g = gate(request);
  if (g instanceof Response) return g;
  if (!sameOrigin(request)) return NextResponse.json({ error: "Bad origin" }, { status: 403 });

  const body = await request.json().catch(() => null);
  if (!body || typeof body.name !== "string" || typeof body.value !== "string") {
    return NextResponse.json({ error: "Malformed request" }, { status: 400 });
  }
  const result = saveSecret({
    name: body.name,
    value: body.value,
    note: typeof body.note === "string" ? body.note : undefined,
    user: g.user,
    confirmOverwrite: body.confirmOverwrite === true,
  });
  if (!result.ok) {
    return NextResponse.json({ error: result.error }, { status: result.status, headers: { "Cache-Control": "no-store" } });
  }
  return NextResponse.json({ ok: true, name: body.name, action: result.action }, { headers: { "Cache-Control": "no-store" } });
}
