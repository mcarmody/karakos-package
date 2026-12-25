/**
 * The release decision. Called only by the release route,
 * after its loopback and token checks. Every refusal that has a row writes a
 * `release_refused` event; a success writes its `fill` event before the
 * password is returned. Nothing here logs.
 */

import * as crypto from "crypto";
import { readFileSync } from "fs";
import { join } from "path";
import type Database from "better-sqlite3";
import {
  KeyUnavailableError,
  OpenError,
  open,
  readKey,
} from "@/lib/logins/seal";
import {
  addEvent,
  extraOriginsOf,
  nowSec,
  type LoginRow,
} from "@/lib/logins/store";
import type { Principal } from "@/lib/logins/principal";
import { secretsDir } from "@/lib/secretsDropbox";

/** The dashboard's own loopback address, as a caller on the same host names it. */
export const releaseHost = (): string => `127.0.0.1:${process.env.DASHBOARD_PORT || "3000"}`;
export const RELEASES_PER_HOUR = 10;

export interface ReleaseRequest {
  site_key: string;
  origin: string;
  errand_id: string;
  errand_title: string;
  requester: string;
  for_principal: Principal;
}

export type ReleaseResult =
  | { status: 200; body: { state: "no_login" | "wrong_site" | "not_for_agents" | "rate_limited" } }
  | { status: 200; body: { state: "paused"; paused_reason: string | null } }
  | { status: 200; body: { username: string; password: string } }
  | { status: 500 | 503; body: { error: "open-failed" | "key-unavailable" } };

export function releaseTokenPath(): string {
  return process.env.LOGINS_RELEASE_TOKEN_PATH || join(secretsDir(), "logins-release-token");
}

const sha256 = (s: string | Buffer) => crypto.createHash("sha256").update(s).digest();

/**
 * Constant-time check of an `Authorization: Bearer` header against the trimmed
 * token file, read on every call. Digests are compared so length leaks nothing.
 * A missing, unreadable or empty file is false.
 */
export function releaseTokenMatches(authorization: string | null): boolean {
  try {
    const match = /^Bearer (\S+)$/.exec(authorization ?? "");
    if (!match) return false;
    const expected = readFileSync(releaseTokenPath(), "utf-8").trim();
    if (expected.length === 0) return false;
    return crypto.timingSafeEqual(sha256(expected), sha256(match[1]));
  } catch {
    return false;
  }
}

function normOrigin(raw: string): string | null {
  try {
    return new URL(raw).origin;
  } catch {
    return null;
  }
}

/** Prefer the principal's own row over a shared one for the same site. */
export function findRowFor(
  db: Database.Database,
  siteKey: string,
  principal: Principal
): LoginRow | undefined {
  return db
    .prepare(
      `SELECT * FROM logins WHERE site_key = ? AND (owner = ? OR owner = 'shared')
       ORDER BY CASE WHEN owner = 'shared' THEN 1 ELSE 0 END, updated_at DESC LIMIT 1`
    )
    .get(siteKey, principal) as LoginRow | undefined;
}

const LOOPBACK = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1"]);

/**
 * The gate shared by the release and result routes: a loopback caller, Host
 * 127.0.0.1:<DASHBOARD_PORT> and the bearer token. Any failure is an empty 404 upstream.
 *
 * Next.js (base-server.js) fills X-Forwarded-For with the socket's remote
 * address on every request that lacks one, so the header is always present
 * in a route handler. A same-host call arrives with exactly one loopback address
 * there; a LAN caller shows its own address, and a proxied caller shows a list
 * or carries nginx's X-Real-IP. Only the single loopback value passes.
 */
export function passesReleaseGate(request: {
  headers: { get(name: string): string | null; has(name: string): boolean };
}): boolean {
  if (request.headers.has("x-real-ip") || request.headers.has("forwarded")) return false;
  const xff = request.headers.get("x-forwarded-for");
  if (xff !== null && !LOOPBACK.has(xff.trim())) return false;
  if (request.headers.get("host") !== releaseHost()) return false;
  return releaseTokenMatches(request.headers.get("authorization"));
}

export function decideRelease(db: Database.Database, req: ReleaseRequest): ReleaseResult {
  const row = findRowFor(db, req.site_key, req.for_principal);
  if (!row) return { status: 200, body: { state: "no_login" } };

  const refuse = (state: string) =>
    addEvent(db, {
      login_id: row.id,
      kind: "release_refused",
      principal_or_agent: req.requester,
      errand_title: req.errand_title,
      errand_id: req.errand_id,
      state,
    });

  const presented = normOrigin(req.origin);
  if (presented === null || (presented !== row.origin && !extraOriginsOf(row).includes(presented))) {
    refuse("wrong_site");
    return { status: 200, body: { state: "wrong_site" } };
  }
  if (row.agent_use === 0) {
    refuse("not_for_agents");
    return { status: 200, body: { state: "not_for_agents" } };
  }
  if (row.paused === 1) {
    refuse("paused");
    return { status: 200, body: { state: "paused", paused_reason: row.paused_reason } };
  }
  // One release row per release: the fill result that follows is a `fill` event too.
  const { n } = db
    .prepare(
      `SELECT COUNT(*) AS n FROM login_events e JOIN logins l ON l.id = e.login_id
       WHERE e.kind = 'fill' AND e.state = 'released' AND l.site_key = ? AND e.ts > ?`
    )
    .get(req.site_key, nowSec() - 3600) as { n: number };
  if (n >= RELEASES_PER_HOUR) {
    refuse("rate_limited");
    return { status: 200, body: { state: "rate_limited" } };
  }

  let password: string;
  try {
    password = open(readKey(), row.id, "password", row.password_ct);
  } catch (err) {
    if (err instanceof KeyUnavailableError) return { status: 503, body: { error: "key-unavailable" } };
    if (err instanceof OpenError) {
      refuse("open-failed");
      return { status: 500, body: { error: "open-failed" } };
    }
    throw err;
  }
  // The fill event is written before the password leaves this function.
  addEvent(db, {
    login_id: row.id,
    kind: "fill",
    principal_or_agent: req.requester,
    errand_title: req.errand_title,
    errand_id: req.errand_id,
    state: "released",
  });
  return { status: 200, body: { username: row.username, password } };
}
