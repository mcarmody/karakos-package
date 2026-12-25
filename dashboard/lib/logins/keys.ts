/**
 * Make the key and the release token on first use. Both are written whole and
 * linked into place, so an existing file is never overwritten and a reader never
 * sees half of one. A store that already holds sealed rows never gets a new key:
 * a missing key then means it was lost, and the routes answer key-unavailable.
 */

import * as crypto from "crypto";
import { chmodSync, existsSync, linkSync, mkdirSync, unlinkSync, writeFileSync } from "fs";
import { dirname } from "path";
import { releaseTokenPath } from "@/lib/logins/release";
import { keyPath } from "@/lib/logins/seal";
import { hasSealedRows } from "@/lib/logins/store";

/** Create `path` with `data`, mode 600. Does nothing when it already exists. */
function createOnce(path: string, data: Buffer | string): void {
  if (existsSync(path)) return;
  mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
  const tmp = `${path}.${crypto.randomBytes(6).toString("hex")}.tmp`;
  writeFileSync(tmp, data, { mode: 0o600, flag: "wx" });
  try {
    chmodSync(tmp, 0o600);
    linkSync(tmp, path);
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== "EEXIST") throw err;
  } finally {
    unlinkSync(tmp);
  }
}

/** Best effort: a failure shows up as key-unavailable when the key is read. */
export function ensureKeys(): void {
  try {
    if (!existsSync(keyPath()) && hasSealedRows()) return;
    createOnce(keyPath(), crypto.randomBytes(32));
    createOnce(releaseTokenPath(), crypto.randomBytes(32).toString("hex") + "\n");
  } catch {
    // An unwritable folder: nothing to say that would not name a path.
  }
}
