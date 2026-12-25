/**
 * Credential drop box: write a named secret into <workspace>/config/secrets
 * (SECRETS_DIR overrides) and keep a names-only index and audit log in
 * <workspace>/data/dropbox (DROPBOX_DIR overrides). One file per secret.
 *
 * Values are written to disk and nowhere else. Nothing in this module returns,
 * logs or throws a value. lib/spawn_env.py reads them for `${secret:<name>}`.
 */
import {
  appendFileSync,
  chmodSync,
  closeSync,
  existsSync,
  fsyncSync,
  mkdirSync,
  openSync,
  readFileSync,
  readdirSync,
  renameSync,
  statSync,
  writeFileSync,
  writeSync,
} from "fs";
import { join } from "path";
import { randomBytes } from "crypto";
import { workspaceRoot } from "@/lib/workspace";

export const NAME_RE = /^[a-z0-9][a-z0-9._-]{1,63}$/;
/** The login store's key and release token live in the same folder. They are not secrets this page manages. */
export const RESERVED_NAMES: ReadonlySet<string> = new Set(["logins-key", "logins-release-token"]);
export const MAX_VALUE_BYTES = 16 * 1024;
export const MAX_NOTE_CHARS = 200;

export const secretsDir = () => process.env.SECRETS_DIR || join(workspaceRoot(), "config", "secrets");
export const dropboxDir = () => process.env.DROPBOX_DIR || join(workspaceRoot(), "data", "dropbox");

/** Create `dir` if needed and keep it owner-only. */
function privateDir(dir: string) {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  try {
    chmodSync(dir, 0o700);
  } catch {
    // Not ours to chmod (some bind mounts); the files are still 0600.
  }
}

export type IndexEntry = { updated_at: string; updated_by: string; note?: string };
export type SecretRow = {
  name: string;
  modified: string;
  note?: string;
};

function readJson<T>(path: string, fallback: T): T {
  try {
    return JSON.parse(readFileSync(path, "utf8")) as T;
  } catch {
    return fallback;
  }
}

function atomicWrite(path: string, data: string, mode: number) {
  const tmp = `${path}.${randomBytes(6).toString("hex")}.tmp`;
  const fd = openSync(tmp, "wx", mode);
  try {
    writeSync(fd, data);
    fsyncSync(fd);
  } finally {
    closeSync(fd);
  }
  chmodSync(tmp, mode);
  renameSync(tmp, path);
}

/** Names-only audit line. Callers pass no value, so none can be logged. */
export function audit(entry: { name: string; user: string; action: string; ok?: boolean }) {
  privateDir(dropboxDir());
  const line = JSON.stringify({ time: new Date().toISOString(), ...entry });
  appendFileSync(join(dropboxDir(), "audit.log"), line + "\n", { mode: 0o600 });
}

export function secretExists(name: string): boolean {
  return existsSync(join(secretsDir(), name));
}

export type SaveResult = { ok: true; action: "create" | "overwrite" } | { ok: false; status: number; error: string };

export function saveSecret(args: {
  name: string;
  value: string;
  note?: string;
  user: string;
  confirmOverwrite: boolean;
}): SaveResult {
  const { name, value, user } = args;
  if (!NAME_RE.test(name)) return { ok: false, status: 400, error: "Invalid name" };
  if (RESERVED_NAMES.has(name)) return { ok: false, status: 400, error: "That name is reserved" };
  if (!value || Buffer.byteLength(value) > MAX_VALUE_BYTES)
    return { ok: false, status: 400, error: "Value is empty or too large" };
  const exists = secretExists(name);
  if (exists && !args.confirmOverwrite)
    return { ok: false, status: 409, error: "Exists; confirm overwrite" };
  const action = exists ? "overwrite" : "create";
  try {
    privateDir(secretsDir());
    privateDir(dropboxDir());
    atomicWrite(join(secretsDir(), name), value, 0o600);
    const indexPath = join(dropboxDir(), "index.json");
    const index = readJson<Record<string, IndexEntry>>(indexPath, {});
    const note = (args.note || "").slice(0, MAX_NOTE_CHARS).trim();
    index[name] = { updated_at: new Date().toISOString(), updated_by: user, ...(note ? { note } : {}) };
    atomicWrite(indexPath, JSON.stringify(index, null, 2), 0o600);
    audit({ name, user, action });
    return { ok: true, action };
  } catch {
    // Deliberately drops the error: fs messages can carry paths, never values,
    // but a generic message is the safe contract.
    try { audit({ name, user, action, ok: false }); } catch { /* ignore */ }
    return { ok: false, status: 500, error: "Write failed" };
  }
}

/** Names, mtimes and notes. Never reads file contents. */
export function listSecrets(): SecretRow[] {
  const index = readJson<Record<string, IndexEntry>>(join(dropboxDir(), "index.json"), {});
  let files: string[] = [];
  try {
    files = readdirSync(secretsDir()).filter((f) => NAME_RE.test(f) && !RESERVED_NAMES.has(f));
  } catch { /* none yet */ }
  const rows: SecretRow[] = [];
  for (const name of files) {
    let st;
    try { st = statSync(join(secretsDir(), name)); } catch { continue; }
    if (!st.isFile()) continue;
    rows.push({ name, modified: st.mtime.toISOString(), note: index[name]?.note });
  }
  return rows.sort((a, b) => a.name.localeCompare(b.name));
}
