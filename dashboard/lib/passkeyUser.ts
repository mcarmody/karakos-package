/**
 * The account allowed to manage passkeys: a dashboard session whose account may
 * reach every page. Middleware treats /api/auth/* as public, so the passkey
 * routes that need a session ask here.
 */

import { NextRequest, NextResponse } from "next/server";
import { sessionUser } from "@/lib/api";
import { permissionsFor } from "@/lib/permissions";

export function passkeyUser(request: NextRequest, message = "Unauthorized"): string | Response {
  const username = sessionUser(request.cookies.get("karakos_session")?.value);
  if (!username) return NextResponse.json({ error: message }, { status: 401 });
  if (permissionsFor(username).pages !== "*") {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 });
  }
  return username;
}
