import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as crypto from "crypto";
import { mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { KeyUnavailableError, OpenError, open, readKey, seal } from "@/lib/logins/seal";

const FIXTURE = "logins-fixture-7f3a";
let dir: string;

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "logins-seal-"));
  process.env.LOGINS_KEY_PATH = join(dir, "key");
});
afterEach(() => {
  delete process.env.LOGINS_KEY_PATH;
  rmSync(dir, { recursive: true, force: true });
});

const key = () => crypto.randomBytes(32);

describe("seal and open", () => {
  it("round-trips a password and notes", () => {
    const k = key();
    const sealed = seal(k, "abc", "password", FIXTURE);
    expect(sealed.startsWith("v1:")).toBe(true);
    expect(sealed).not.toContain(FIXTURE);
    expect(open(k, "abc", "password", sealed)).toBe(FIXTURE);
    expect(open(k, "abc", "notes", seal(k, "abc", "notes", "näive ☃"))).toBe("näive ☃");
  });

  it("lays out nonce(12) || ciphertext || tag(16)", () => {
    const raw = Buffer.from(seal(key(), "abc", "password", FIXTURE).slice(3), "base64");
    expect(raw.length).toBe(12 + Buffer.byteLength(FIXTURE) + 16);
  });

  it("uses a fresh nonce every time", () => {
    const k = key();
    const a = seal(k, "abc", "password", FIXTURE);
    const b = seal(k, "abc", "password", FIXTURE);
    expect(a).not.toBe(b);
    expect(Buffer.from(a.slice(3), "base64").subarray(0, 12)).not.toEqual(
      Buffer.from(b.slice(3), "base64").subarray(0, 12)
    );
  });

  it("fails to open a ciphertext moved to another row or field", () => {
    const k = key();
    const sealed = seal(k, "row-1", "password", FIXTURE);
    expect(() => open(k, "row-2", "password", sealed)).toThrow(OpenError);
    expect(() => open(k, "row-1", "notes", sealed)).toThrow(OpenError);
  });

  it("fails on the wrong key, a flipped byte, or a bad prefix", () => {
    const k = key();
    const sealed = seal(k, "r", "password", FIXTURE);
    expect(() => open(key(), "r", "password", sealed)).toThrow(OpenError);
    const raw = Buffer.from(sealed.slice(3), "base64");
    raw[14] ^= 1;
    expect(() => open(k, "r", "password", "v1:" + raw.toString("base64"))).toThrow(OpenError);
    expect(() => open(k, "r", "password", "v2:" + sealed.slice(3))).toThrow(OpenError);
    expect(() => open(k, "r", "password", "v1:AAAA")).toThrow(OpenError);
  });
});

describe("readKey", () => {
  it("reads exactly 32 raw bytes from LOGINS_KEY_PATH", () => {
    const k = key();
    writeFileSync(process.env.LOGINS_KEY_PATH!, k);
    expect(readKey().equals(k)).toBe(true);
  });

  it("is unavailable when missing or the wrong length", () => {
    expect(() => readKey()).toThrow(KeyUnavailableError);
    writeFileSync(process.env.LOGINS_KEY_PATH!, crypto.randomBytes(31));
    expect(() => readKey()).toThrow(KeyUnavailableError);
    writeFileSync(process.env.LOGINS_KEY_PATH!, crypto.randomBytes(33));
    expect(() => readKey()).toThrow(KeyUnavailableError);
  });

  it("reads the file on every call (a rotated key is picked up)", () => {
    const a = key();
    const b = key();
    writeFileSync(process.env.LOGINS_KEY_PATH!, a);
    expect(readKey().equals(a)).toBe(true);
    writeFileSync(process.env.LOGINS_KEY_PATH!, b);
    expect(readKey().equals(b)).toBe(true);
  });
});
