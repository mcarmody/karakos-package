/**
 * Shared helpers for the /api/logins routes. Route files may export only HTTP
 * methods, so everything else lives here. Nothing in this module logs, and no
 * request body is ever echoed or logged.
 */

import { NextRequest, NextResponse } from "next/server";
import { sessionUser } from "@/lib/api";
import { ensureKeys } from "@/lib/logins/keys";
import { principalFor, type Principal } from "@/lib/logins/principal";
import { KeyUnavailableError, readKey } from "@/lib/logins/seal";

export const MAX_BODY_BYTES = 64 * 1024;

export const json = (body: unknown, status = 200) =>
  NextResponse.json(body, { status, headers: { "Cache-Control": "no-store" } });

/** An empty 404, the same for every refusal that must not say why. */
export const notFound = () =>
  new Response(null, { status: 404, headers: { "Cache-Control": "no-store" } });

export const keyUnavailable = () => json({ error: "key-unavailable" }, 503);

/**
 * The caller's principal, from the dashboard session. No session: 401. A user
 * who is not an unrestricted dashboard account: 404, on every route.
 */
export function principalOf(request: NextRequest): { principal: Principal } | Response {
  const user = sessionUser(request.cookies.get("karakos_session")?.value);
  if (!user) return json({ error: "Unauthorized" }, 401);
  const principal = principalFor(user);
  if (!principal) return notFound();
  return { principal };
}

/** Read a bounded JSON object body, or null. */
export async function readObject(request: NextRequest): Promise<Record<string, unknown> | null> {
  const declared = Number(request.headers.get("content-length"));
  if (declared > MAX_BODY_BYTES) return null;
  let text: string;
  try {
    text = await request.text();
  } catch {
    return null;
  }
  if (text.length > MAX_BODY_BYTES) return null;
  try {
    const parsed: unknown = JSON.parse(text);
    return parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

export const badRequest = (reason: string) => json({ error: "bad-request", reason }, 400);

/** The key, or the 503 response. The first use of an empty store creates it. */
export function keyOrResponse(): Buffer | Response {
  ensureKeys();
  try {
    return readKey();
  } catch (err) {
    if (err instanceof KeyUnavailableError) return keyUnavailable();
    throw err;
  }
}

export const isString = (v: unknown, min: number, max: number): v is string =>
  typeof v === "string" && v.length >= min && v.length <= max;
