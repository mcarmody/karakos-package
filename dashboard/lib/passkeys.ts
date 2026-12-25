/**
 * Passkey (WebAuthn) storage and relying-party config for the dashboard.
 *
 * A passkey replaces a password with a key the device holds and releases on a
 * face or fingerprint check. It is used to sign in, and for Show on a saved
 * website login.
 *
 * Storage is a JSON file rather than the sqlite in lib/db.ts on purpose: that
 * database is replaced wholesale by its own tooling. A handful of credentials
 * that must survive that is its own file.
 *
 * WebAuthn is bound to an origin and a relying-party ID, and browsers offer it
 * only over HTTPS or on localhost. PASSKEY_RP_ID and PASSKEY_ORIGINS have no
 * default host: unset, only a dashboard opened as localhost has passkeys.
 */

import * as fs from "fs";
import * as path from "path";
import { workspaceRoot } from "@/lib/workspace";

export type StoredCredential = {
  /** base64url credential ID, as returned by the authenticator. */
  id: string;
  /** base64url COSE public key. */
  publicKey: string;
  /** Signature counter; some authenticators keep it at 0 forever. */
  counter: number;
  /** Which dashboard account this passkey signs in as. */
  username: string;
  /** Human label so a lost phone can be identified in the list. */
  deviceName: string;
  /** Transports hint, improves the browser's device picker. */
  transports?: string[];
  createdAt: string;
  lastUsedAt: string | null;
};

const storePath = (): string =>
  process.env.PASSKEY_STORE_PATH || path.join(workspaceRoot(), "data", "dashboard-passkeys.json");

export interface RelyingParty {
  /** The registrable domain the dashboard is served from, without scheme or port. */
  rpID: string;
  /** Origins accepted during verification. */
  origins: string[];
}

const hostnameOf = (url: string): string | null => {
  try {
    return new URL(url).hostname;
  } catch {
    return null;
  }
};

/**
 * Who this dashboard says it is to a browser, or null when it cannot use
 * passkeys on this request. A passkey is scoped to its rpID forever, so
 * changing PASSKEY_RP_ID invalidates every credential already registered.
 */
export function relyingParty(headers: { get(name: string): string | null }): RelyingParty | null {
  const rpID = (process.env.PASSKEY_RP_ID || "").trim();
  if (rpID) {
    const origins = (process.env.PASSKEY_ORIGINS || `https://${rpID}`)
      .split(",")
      .map((o) => o.trim())
      .filter(Boolean);
    return { rpID, origins };
  }
  const host = headers.get("host") ?? "";
  if (hostnameOf(`http://${host}`) !== "localhost") return null;
  // Behind a proxy that rewrites Host, the browser's own Origin is not localhost.
  const origin = headers.get("origin");
  if (origin !== null && hostnameOf(origin) !== "localhost") return null;
  return { rpID: "localhost", origins: [`http://${host}`, `https://${host}`] };
}

export const NO_RELYING_PARTY = "passkeys-need-https";

/** Shown in the OS prompt. */
export const RP_NAME = process.env.PASSKEY_RP_NAME || "Karakos Dashboard";

function readStore(): StoredCredential[] {
  try {
    const raw = fs.readFileSync(storePath(), "utf-8");
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    // Missing file is the normal first-run state, not an error.
    return [];
  }
}

function writeStore(creds: StoredCredential[]): void {
  const STORE_PATH = storePath();
  fs.mkdirSync(path.dirname(STORE_PATH), { recursive: true });
  // Write-and-rename so a crash mid-write cannot leave a truncated file that
  // locks every passkey out at once.
  const tmp = `${STORE_PATH}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(creds, null, 2), { mode: 0o600 });
  fs.renameSync(tmp, STORE_PATH);
}

export function listCredentials(username?: string): StoredCredential[] {
  const all = readStore();
  if (!username) return all;
  return all.filter((c) => c.username.toLowerCase() === username.toLowerCase());
}

export function findCredential(id: string): StoredCredential | undefined {
  return readStore().find((c) => c.id === id);
}

export function saveCredential(cred: StoredCredential): void {
  const all = readStore().filter((c) => c.id !== cred.id);
  all.push(cred);
  writeStore(all);
}

export function deleteCredential(id: string, username: string): boolean {
  const all = readStore();
  // Scoped by username so one account cannot delete another's passkey by id.
  const next = all.filter(
    (c) => !(c.id === id && c.username.toLowerCase() === username.toLowerCase())
  );
  if (next.length === all.length) return false;
  writeStore(next);
  return true;
}

export function updateCounter(id: string, counter: number): void {
  const all = readStore();
  const cred = all.find((c) => c.id === id);
  if (!cred) return;
  cred.counter = counter;
  cred.lastUsedAt = new Date().toISOString();
  writeStore(all);
}

/**
 * Challenges, held in memory for five minutes.
 *
 * In-memory is correct here and not laziness: the challenge is single-use and
 * short-lived, and the dashboard runs as one `next start` process, so there is
 * no second replica to miss it. It also means a dashboard restart mid-login
 * fails that one attempt — which is the right failure, since a challenge that
 * survives a restart is a challenge worth replaying.
 */
const CHALLENGE_TTL_MS = 5 * 60 * 1000;
const challenges = new Map<string, { challenge: string; expires: number }>();

export function putChallenge(key: string, challenge: string): void {
  // Opportunistic sweep: this map only ever holds a household's worth of
  // entries, so a full scan on write is cheaper than a timer.
  const now = Date.now();
  for (const [k, v] of challenges) {
    if (v.expires < now) challenges.delete(k);
  }
  challenges.set(key, { challenge, expires: now + CHALLENGE_TTL_MS });
}

export function takeChallenge(key: string): string | null {
  const entry = challenges.get(key);
  // Single use: consumed whether or not verification then succeeds.
  challenges.delete(key);
  if (!entry || entry.expires < Date.now()) return null;
  return entry.challenge;
}
