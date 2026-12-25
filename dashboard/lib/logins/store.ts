/**
 * The website login store. One SQLite file, mode 600, at LOGINS_DB_PATH
 * (default <workspace>/data/logins.db). Passwords and notes are stored only as
 * sealed text (lib/logins/seal.ts). Nothing here logs.
 *
 * Timestamps are unix seconds. The path is resolved per call so tests can
 * redirect it; each call opens and closes its own handle.
 */

import Database from "better-sqlite3";
import * as crypto from "crypto";
import { chmodSync, closeSync, existsSync, mkdirSync, openSync } from "fs";
import { dirname, join } from "path";
import type { Owner } from "@/lib/logins/principal";
import { workspaceRoot } from "@/lib/workspace";

export const EVENT_KINDS = [
  "fill",
  "try",
  "show",
  "create",
  "update",
  "delete",
  "owner_change",
  "release_refused",
] as const;
export type EventKind = (typeof EVENT_KINDS)[number];

export interface LoginRow {
  id: string;
  owner: Owner;
  site_key: string;
  label: string;
  login_url: string;
  origin: string;
  extra_origins: string;
  username: string;
  password_ct: string;
  notes_ct: string | null;
  agent_use: number;
  paused: number;
  paused_reason: string | null;
  created_at: number;
  updated_at: number;
  updated_by: string;
}

export interface NewEvent {
  login_id: string;
  kind: EventKind;
  principal_or_agent: string;
  errand_title?: string | null;
  errand_id?: string | null;
  state?: string | null;
  step?: string | null;
}

export function dbPath(): string {
  return process.env.LOGINS_DB_PATH || join(workspaceRoot(), "data", "logins.db");
}

const SCHEMA = `
CREATE TABLE IF NOT EXISTS logins (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  site_key TEXT NOT NULL,
  label TEXT NOT NULL,
  login_url TEXT NOT NULL,
  origin TEXT NOT NULL,
  extra_origins TEXT NOT NULL DEFAULT '[]',
  username TEXT NOT NULL,
  password_ct TEXT NOT NULL,
  notes_ct TEXT,
  agent_use INTEGER NOT NULL DEFAULT 1,
  paused INTEGER NOT NULL DEFAULT 0,
  paused_reason TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  updated_by TEXT NOT NULL,
  UNIQUE (site_key, username, owner)
);
CREATE TABLE IF NOT EXISTS login_events (
  id TEXT PRIMARY KEY,
  login_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  principal_or_agent TEXT NOT NULL,
  errand_title TEXT,
  errand_id TEXT,
  state TEXT,
  step TEXT,
  ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS login_events_login ON login_events (login_id);
CREATE INDEX IF NOT EXISTS login_events_kind_ts ON login_events (kind, ts);
`;

/** Open the store, creating the file (mode 600) and tables on first use. */
export function openStore(): Database.Database {
  const path = dbPath();
  if (!existsSync(path)) {
    mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
    closeSync(openSync(path, "a", 0o600));
  }
  chmodSync(path, 0o600);
  const db = new Database(path);
  db.pragma("busy_timeout = 3000");
  db.exec(SCHEMA);
  return db;
}

/** True when any row holds sealed text, so a key must already exist for it. */
export function hasSealedRows(): boolean {
  return withStore((db) => db.prepare("SELECT 1 FROM logins LIMIT 1").get() !== undefined);
}

/** Run `fn` with an open store and always close it. */
export function withStore<T>(fn: (db: Database.Database) => T): T {
  const db = openStore();
  try {
    return fn(db);
  } finally {
    db.close();
  }
}

export const newId = (): string => crypto.randomBytes(12).toString("hex");
export const nowSec = (): number => Math.floor(Date.now() / 1000);

/** Slug from a login URL's host: lowercase, no leading `www.`, runs of non-alphanumerics become `-`. */
export function siteKeyFrom(loginUrl: string): string {
  const host = new URL(loginUrl).hostname.toLowerCase().replace(/^www\./, "");
  return host.replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
}

/** http(s) only. Returns the URL, its origin and a slug, or null. */
export function parseLoginUrl(raw: unknown): { url: string; origin: string; siteKey: string } | null {
  if (typeof raw !== "string" || raw.length === 0 || raw.length > 2000) return null;
  try {
    const u = new URL(raw);
    if (u.protocol !== "https:" && u.protocol !== "http:") return null;
    if (!u.hostname) return null;
    const siteKey = siteKeyFrom(raw);
    if (!siteKey) return null;
    return { url: u.toString(), origin: u.origin, siteKey };
  } catch {
    return null;
  }
}

/** Normalise a list of extra origins; null when any entry is not an http(s) origin. */
export function parseOrigins(raw: unknown): string[] | null {
  if (!Array.isArray(raw) || raw.length > 10) return null;
  const out: string[] = [];
  for (const entry of raw) {
    if (typeof entry !== "string") return null;
    try {
      const u = new URL(entry);
      if (u.protocol !== "https:" && u.protocol !== "http:") return null;
      if (!out.includes(u.origin)) out.push(u.origin);
    } catch {
      return null;
    }
  }
  return out;
}

export function extraOriginsOf(row: Pick<LoginRow, "extra_origins">): string[] {
  try {
    const parsed: unknown = JSON.parse(row.extra_origins);
    return Array.isArray(parsed) ? parsed.filter((o): o is string => typeof o === "string") : [];
  } catch {
    return [];
  }
}

export function addEvent(db: Database.Database, e: NewEvent): void {
  db.prepare(
    `INSERT INTO login_events (id, login_id, kind, principal_or_agent, errand_title, errand_id, state, step, ts)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`
  ).run(
    newId(),
    e.login_id,
    e.kind,
    e.principal_or_agent,
    e.errand_title ?? null,
    e.errand_id ?? null,
    e.state ?? null,
    e.step ?? null,
    nowSec()
  );
}

export function getRow(db: Database.Database, id: string): LoginRow | undefined {
  return db.prepare("SELECT * FROM logins WHERE id = ?").get(id) as LoginRow | undefined;
}

/** The row, only when `principal` may see it (their own, or shared). */
export function getVisible(
  db: Database.Database,
  id: string,
  principal: string
): LoginRow | undefined {
  const row = getRow(db, id);
  return row && (row.owner === principal || row.owner === "shared") ? row : undefined;
}

/** What a principal sees of a row. No ciphertext, no plaintext. */
export interface LoginView {
  id: string;
  owner: Owner;
  site_key: string;
  label: string;
  login_url: string;
  origin: string;
  extra_origins: string[];
  username: string;
  agent_use: boolean;
  paused: boolean;
  paused_reason: string | null;
  updated_at: number;
  last_event: {
    kind: EventKind;
    state: string | null;
    ts: number;
    principal_or_agent: string;
  } | null;
}

export function viewOf(db: Database.Database, row: LoginRow): LoginView {
  const ev = db
    .prepare(
      `SELECT kind, state, ts, principal_or_agent FROM login_events
       WHERE login_id = ? ORDER BY rowid DESC LIMIT 1`
    )
    .get(row.id) as LoginView["last_event"] | undefined;
  return {
    id: row.id,
    owner: row.owner,
    site_key: row.site_key,
    label: row.label,
    login_url: row.login_url,
    origin: row.origin,
    extra_origins: extraOriginsOf(row),
    username: row.username,
    agent_use: row.agent_use === 1,
    paused: row.paused === 1,
    paused_reason: row.paused_reason,
    updated_at: row.updated_at,
    last_event: ev ?? null,
  };
}

/** Rows `principal` may see: their own plus shared, ordered by label. */
export function listFor(db: Database.Database, principal: string): LoginView[] {
  const rows = db
    .prepare("SELECT * FROM logins WHERE owner = ? OR owner = 'shared' ORDER BY label COLLATE NOCASE, id")
    .all(principal) as LoginRow[];
  return rows.map((r) => viewOf(db, r));
}

export function isUniqueViolation(err: unknown): boolean {
  return (
    typeof err === "object" &&
    err !== null &&
    (err as { code?: string }).code === "SQLITE_CONSTRAINT_UNIQUE"
  );
}
