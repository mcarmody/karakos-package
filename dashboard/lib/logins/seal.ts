/**
 * Sealing for the login store. aes-256-gcm from node:crypto.
 *
 * Format: `v1:` + base64(nonce 12 || ciphertext || tag 16). The associated data
 * is `logins:v1:<id>:<field>`, so a ciphertext copied to another row (or
 * another field) fails to open.
 *
 * The key is 32 raw bytes in the file at LOGINS_KEY_PATH (default
 * <workspace>/config/secrets/logins-key). It is read inside the handlers that
 * seal or open, passed down as an argument, and never held in a module-level
 * variable. It is never taken from an environment variable's value, only its
 * path.
 */

import * as crypto from "crypto";
import { readFileSync } from "fs";
import { join } from "path";
import { secretsDir } from "@/lib/secretsDropbox";

export type SealField = "password" | "notes";

export class KeyUnavailableError extends Error {
  constructor() {
    super("key-unavailable");
  }
}

export class OpenError extends Error {
  constructor() {
    super("open-failed");
  }
}

const VERSION = "v1:";
const NONCE_BYTES = 12;
const TAG_BYTES = 16;

export function keyPath(): string {
  return process.env.LOGINS_KEY_PATH || join(secretsDir(), "logins-key");
}

/** Read the key from disk. Throws KeyUnavailableError when missing or not exactly 32 bytes. */
export function readKey(): Buffer {
  let key: Buffer;
  try {
    key = readFileSync(keyPath());
  } catch {
    throw new KeyUnavailableError();
  }
  if (key.length !== 32) throw new KeyUnavailableError();
  return key;
}

function aad(id: string, field: SealField): Buffer {
  return Buffer.from(`logins:v1:${id}:${field}`, "utf8");
}

export function seal(key: Buffer, id: string, field: SealField, plaintext: string): string {
  const nonce = crypto.randomBytes(NONCE_BYTES);
  const cipher = crypto.createCipheriv("aes-256-gcm", key, nonce);
  cipher.setAAD(aad(id, field));
  const ct = Buffer.concat([cipher.update(plaintext, "utf8"), cipher.final()]);
  return VERSION + Buffer.concat([nonce, ct, cipher.getAuthTag()]).toString("base64");
}

export function open(key: Buffer, id: string, field: SealField, sealed: string): string {
  try {
    if (!sealed.startsWith(VERSION)) throw new OpenError();
    const raw = Buffer.from(sealed.slice(VERSION.length), "base64");
    if (raw.length < NONCE_BYTES + TAG_BYTES) throw new OpenError();
    const nonce = raw.subarray(0, NONCE_BYTES);
    const tag = raw.subarray(raw.length - TAG_BYTES);
    const ct = raw.subarray(NONCE_BYTES, raw.length - TAG_BYTES);
    const decipher = crypto.createDecipheriv("aes-256-gcm", key, nonce);
    decipher.setAAD(aad(id, field));
    decipher.setAuthTag(tag);
    return Buffer.concat([decipher.update(ct), decipher.final()]).toString("utf8");
  } catch {
    throw new OpenError();
  }
}
