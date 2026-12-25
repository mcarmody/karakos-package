import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { fetchPendingAsks, resolveAsk } from "@/lib/asks";

// The dashboard against the package's own ask files and bin/ask.py.
let root: string;
const saved = { ...process.env };

const write = (dir: string, id: string, over: Record<string, unknown> = {}) =>
  writeFileSync(
    join(root, dir, `${id}.json`),
    JSON.stringify({ id, status: "pending", created_at: 5, channel_id: "1", title: "t", problem: "p", options: [], ...over })
  );

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "logins-asks-"));
  mkdirSync(join(root, "data", "asks"), { recursive: true });
  mkdirSync(join(root, "bin"));
  symlinkSync(join(__dirname, "..", "..", "bin", "ask.py"), join(root, "bin", "ask.py"));
  process.env.KARAKOS_HOME = root;
  delete process.env.DISCORD_BOT_TOKEN;
  delete process.env.DISCORD_BOT_TOKEN_PRIMARY;
});
afterEach(() => {
  process.env = { ...saved };
  rmSync(root, { recursive: true, force: true });
});

describe("fetchPendingAsks", () => {
  it("reads the pending asks with their login block, and nothing else", async () => {
    write("data/asks", "ask-000001", { login: { site_key: "a" } });
    write("data/asks", "ask-000002", { status: "answered" });
    write("data/asks", "ask-000003");
    writeFileSync(join(root, "data/asks", "ask-000004.json"), "{half");
    writeFileSync(join(root, "data/asks", "other.json"), "{}");
    expect(await fetchPendingAsks()).toEqual({
      asks: [
        { id: "ask-000001", created_at: 5, login: { site_key: "a" } },
        { id: "ask-000003", created_at: 5 },
      ],
    });
  });

  it("follows config/asks.json state_dir, and refuses one outside the workspace", async () => {
    mkdirSync(join(root, "config"));
    mkdirSync(join(root, "state", "asks"), { recursive: true });
    write("state/asks", "ask-000009");
    writeFileSync(join(root, "config", "asks.json"), JSON.stringify({ state_dir: "state/asks" }));
    expect((await fetchPendingAsks()).asks.map((a) => a.id)).toEqual(["ask-000009"]);
    writeFileSync(join(root, "config", "asks.json"), JSON.stringify({ state_dir: "../elsewhere" }));
    expect((await fetchPendingAsks()).asks).toEqual([]);
  });
});

describe("resolveAsk", () => {
  it("closes the ask through bin/ask.py with the note", async () => {
    write("data/asks", "ask-000001");
    expect(await resolveAsk("ask-000001", "Alex saved the Example login")).toBe(true);
    const ask = JSON.parse(readFileSync(join(root, "data/asks", "ask-000001.json"), "utf8"));
    expect(ask).toMatchObject({ status: "resolved", note: "Alex saved the Example login" });
    expect((await fetchPendingAsks()).asks).toEqual([]);
  });

  it("is false for an unknown, closed or malformed id", async () => {
    write("data/asks", "ask-000002", { status: "cancelled" });
    expect(await resolveAsk("ask-000002", "n")).toBe(false);
    expect(await resolveAsk("ask-0000ff", "n")).toBe(false);
    expect(await resolveAsk("../x", "n")).toBe(false);
  });
});
