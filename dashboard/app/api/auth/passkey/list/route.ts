import { NextRequest, NextResponse } from "next/server";
import { passkeyUser } from "@/lib/passkeyUser";
import { listCredentials, deleteCredential } from "@/lib/passkeys";

/**
 * List and remove this account's passkeys.
 *
 * Both handlers check the session themselves. Middleware treats the whole
 * of /api/auth/* as public so the login endpoints are reachable before there
 * is a session — which means these two would otherwise be wide open.
 */
export async function GET(request: NextRequest) {
  const username = passkeyUser(request);
  if (username instanceof Response) return username;

  // Public keys and counters are deliberately not returned — the browser has
  // no use for them and this response is the easiest thing in the system to
  // accidentally log.
  return NextResponse.json({
    passkeys: listCredentials(username).map((c) => ({
      id: c.id,
      deviceName: c.deviceName,
      createdAt: c.createdAt,
      lastUsedAt: c.lastUsedAt,
    })),
  });
}

export async function DELETE(request: NextRequest) {
  const username = passkeyUser(request);
  if (username instanceof Response) return username;

  const body = await request.json().catch(() => null);
  if (typeof body?.id !== "string") {
    return NextResponse.json({ error: "Malformed request" }, { status: 400 });
  }

  // deleteCredential scopes by username as well as id, so a known credential
  // id belonging to another account is a no-op rather than a deletion.
  const removed = deleteCredential(body.id, username);
  if (!removed) {
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  }

  return NextResponse.json({ deleted: true });
}
