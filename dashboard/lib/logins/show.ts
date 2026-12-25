/**
 * Show. A password is revealed only behind a fresh
 * WebAuthn assertion (user verification required) from a passkey that belongs
 * to the signed-in account. Challenges live in memory: single use, two minutes,
 * bound to the login and the session. Nothing here logs.
 */

import * as crypto from "crypto";
import type Database from "better-sqlite3";
import { nowSec } from "@/lib/logins/store";

export const CHALLENGE_TTL_MS = 2 * 60 * 1000;
export const SHOWS_PER_HOUR = 10;

interface Pending {
  challenge: string;
  loginId: string;
  user: string;
  session: string;
  expires: number;
}

const pending = new Map<string, Pending>();

const digest = (s: string) => crypto.createHash("sha256").update(s).digest("hex");

export function putShowChallenge(
  challenge: string,
  loginId: string,
  user: string,
  sessionToken: string
): string {
  const now = Date.now();
  for (const [k, v] of pending) if (v.expires < now) pending.delete(k);
  const handle = crypto.randomBytes(16).toString("base64url");
  pending.set(handle, {
    challenge,
    loginId,
    user,
    session: digest(sessionToken),
    expires: now + CHALLENGE_TTL_MS,
  });
  return handle;
}

/** Single use: consumed whether or not it matches. Null when unknown, expired or bound elsewhere. */
export function takeShowChallenge(
  handle: string,
  loginId: string,
  user: string,
  sessionToken: string
): string | null {
  const entry = pending.get(handle);
  pending.delete(handle);
  if (!entry || entry.expires < Date.now()) return null;
  if (entry.loginId !== loginId || entry.user !== user || entry.session !== digest(sessionToken)) return null;
  return entry.challenge;
}

export function showsInLastHour(db: Database.Database, loginId: string): number {
  const { n } = db
    .prepare("SELECT COUNT(*) AS n FROM login_events WHERE login_id = ? AND kind = 'show' AND ts > ?")
    .get(loginId, nowSec() - 3600) as { n: number };
  return n;
}
