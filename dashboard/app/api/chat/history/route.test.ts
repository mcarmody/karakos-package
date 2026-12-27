import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mkdtempSync, rmSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";
import Database from "better-sqlite3";

// Module-reset dance: both
// SESSION_SECRET (lib/api.ts) and AGENT_SERVER_DB (lib/db.ts) are read at
// module-load time, so env has to be in place before the dynamic import.
const ENV_KEYS = ["AGENT_SERVER_DB_PATH", "DASHBOARD_PERMISSIONS"] as const;
let saved: Record<string, string | undefined>;
let tempDir: string;
let dbPath: string;
let apiMod: typeof import("@/lib/api");
let GET: typeof import("./route").GET;

interface Row {
  message_id: string;
  content: string;
  response?: string | null;
  created_at: string;
  posted_at?: string | null;
  processed?: number;
  agent?: string;
}

function seed(rows: Row[]) {
  const db = new Database(dbPath);
  db.exec(`
    CREATE TABLE IF NOT EXISTS message_queue (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      agent TEXT NOT NULL,
      channel TEXT NOT NULL,
      message_id TEXT NOT NULL,
      content TEXT NOT NULL,
      response TEXT,
      created_at TEXT NOT NULL,
      posted_at TEXT,
      processed INTEGER NOT NULL DEFAULT 0
    );
  `);
  const insert = db.prepare(
    `INSERT INTO message_queue (agent, channel, message_id, content, response, created_at, posted_at, processed)
     VALUES (@agent, 'dashboard', @message_id, @content, @response, @created_at, @posted_at, @processed)`
  );
  for (const row of rows) {
    insert.run({
      // Seed under the literal name the route queries.
      agent: "alpha",
      response: null,
      posted_at: null,
      processed: 0,
      ...row,
    });
  }
  db.close();
}

beforeEach(async () => {
  saved = {};
  for (const k of ENV_KEYS) {
    saved[k] = process.env[k];
    delete process.env[k];
  }
  tempDir = mkdtempSync(join(tmpdir(), "karakos-chat-history-test-"));
  dbPath = join(tempDir, "agent-server.db");
  seed([]);
  process.env.AGENT_SERVER_DB_PATH = dbPath;
  process.env.SESSION_SECRET = "test-secret-for-vitest";

  vi.resetModules();
  apiMod = await import("@/lib/api");
  ({ GET } = await import("./route"));
});

afterEach(() => {
  for (const k of ENV_KEYS) {
    if (saved[k] === undefined) delete process.env[k];
    else process.env[k] = saved[k];
  }
  rmSync(tempDir, { recursive: true, force: true });
});

function req(cookie?: string): NextRequest {
  const headers = new Headers();
  if (cookie) headers.set("cookie", `karakos_session=${cookie}`);
  return new NextRequest("http://localhost/api/chat/history?agent=alpha", { headers });
}

interface OutMessage {
  role: "user" | "assistant";
  content: string;
  ts: string;
  messageId: string;
  processed?: number;
  turnEndedAt?: string;
}

async function history(): Promise<OutMessage[]> {
  const res = await GET(req(apiMod.generateSessionToken("tester")));
  expect(res.status).toBe(200);
  const { messages } = await res.json();
  return messages as OutMessage[];
}

const assistants = (msgs: OutMessage[]) => msgs.filter((m) => m.role === "assistant");

describe("GET /api/chat/history — turn-end signal", () => {
  it("reports posted_at as the turn's end time, not created_at", async () => {
    seed([
      {
        message_id: "m1",
        content: "how goes it?",
        response: "fine",
        created_at: "2026-08-26 17:18:16",
        posted_at: "2026-08-26 17:28:21",
        processed: 2,
      },
    ]);
    const [a] = assistants(await history());
    expect(a.turnEndedAt).toBe("2026-08-26 17:28:21");
    // The distinction is the whole point: created_at is when the message was
    // queued, which for a long turn is many minutes before it ended.
    expect(a.turnEndedAt).not.toBe(a.ts);
  });

  it("stamps a SILENT turn — one that completed with no response text at all", async () => {
    seed([
      {
        message_id: "m1",
        content: "thanks, any ETA?",
        response: "", // supervisor's PASS_SKIP path: complete, said nothing
        created_at: "2026-08-26 17:05:58",
        posted_at: "2026-08-26 17:07:41",
        processed: 2,
      },
    ]);
    const [a] = assistants(await history());
    expect(a).toBeDefined();
    expect(a.content).toBe("");
    // This is the case the feature exists for. No text to anchor to, but a
    // real recorded end time — so the client can still draw the boundary.
    expect(a.turnEndedAt).toBe("2026-08-26 17:07:41");
  });

  it("leaves a still-running turn unstamped", async () => {
    seed([
      {
        message_id: "m1",
        content: "working on it",
        response: "partial…",
        created_at: "2026-08-26 17:30:00",
        processed: 1, // in progress
      },
    ]);
    const [a] = assistants(await history());
    expect(a.processed).toBe(1);
    expect(a.turnEndedAt).toBeUndefined();
  });

  it("falls back to created_at on the crash path, which never writes posted_at", async () => {
    seed([
      {
        message_id: "m1",
        content: "boom",
        response: "[sidecar error: ...]",
        created_at: "2026-08-26 17:40:00",
        posted_at: null, // mark_failed() does not stamp it
        processed: 3,
      },
    ]);
    const [a] = assistants(await history());
    expect(a.turnEndedAt).toBe("2026-08-26 17:40:00");
  });

  it("stamps every turn in a run of consecutive silent ones", async () => {
    seed([
      { message_id: "m1", content: "one", response: "", created_at: "2026-08-26 17:00:00", posted_at: "2026-08-26 17:01:00", processed: 2 },
      { message_id: "m2", content: "two", response: "", created_at: "2026-08-26 17:02:00", posted_at: "2026-08-26 17:03:00", processed: 2 },
      { message_id: "m3", content: "three", response: "", created_at: "2026-08-26 17:04:00", posted_at: "2026-08-26 17:05:00", processed: 2 },
    ]);
    const ends = assistants(await history()).map((m) => m.turnEndedAt);
    expect(ends).toEqual(["2026-08-26 17:01:00", "2026-08-26 17:03:00", "2026-08-26 17:05:00"]);
  });

  it("keeps the existing shape — user line then assistant, chronological", async () => {
    seed([
      { message_id: "m1", content: "first", response: "r1", created_at: "2026-08-26 17:00:00", posted_at: "2026-08-26 17:00:30", processed: 2 },
      { message_id: "m2", content: "second", response: "r2", created_at: "2026-08-26 17:05:00", posted_at: "2026-08-26 17:05:30", processed: 2 },
    ]);
    const msgs = await history();
    expect(msgs.map((m) => [m.role, m.content])).toEqual([
      ["user", "first"],
      ["assistant", "r1"],
      ["user", "second"],
      ["assistant", "r2"],
    ]);
  });
});

describe("GET /api/chat/history — PASS handling", () => {
  it("blanks a literal PASS reply but keeps the turn boundary; leaves real replies alone", async () => {
    seed([
      { message_id: "p1", content: "ambient chatter", response: " PASS\n", created_at: "2026-09-30 17:00:00", posted_at: "2026-09-30 17:00:05", processed: 2 },
      { message_id: "p2", content: "hi", response: "PASS the salt", created_at: "2026-09-30 17:01:00", posted_at: "2026-09-30 17:01:05", processed: 2 },
    ]);
    const [a, b] = assistants(await history());
    expect(a.content).toBe("");
    expect(a.turnEndedAt).toBe("2026-09-30 17:00:05");
    expect(b.content).toBe("PASS the salt");
  });
});

describe("GET /api/chat/history — shared channel mirror", () => {
  function seedMirror() {
    const db = new Database(dbPath);
    db.exec(`
      CREATE TABLE IF NOT EXISTS channel_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id TEXT UNIQUE NOT NULL,
        channel_id TEXT NOT NULL,
        channel_name TEXT NOT NULL,
        agent TEXT,
        author TEXT NOT NULL,
        author_id TEXT DEFAULT '0',
        is_bot INTEGER DEFAULT 0,
        webhook_id TEXT,
        content TEXT NOT NULL DEFAULT '',
        reply_to_id TEXT,
        reply_to_author TEXT,
        reply_to_preview TEXT,
        attachments TEXT,
        reactions TEXT,
        source TEXT NOT NULL DEFAULT 'discord',
        status TEXT NOT NULL DEFAULT 'sent',
        edited_at TEXT,
        deleted INTEGER DEFAULT 0,
        is_dm INTEGER DEFAULT 0,
        is_private INTEGER DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
      );
    `);
    return db;
  }

  it("merges old dashboard messages, Discord messages, and unanswered messages in order", async () => {
    seed([
      {
        message_id: "dash-1",
        content: "from dashboard",
        response: "reply to dash",
        created_at: "2026-12-27 10:00:00",
        posted_at: "2026-12-27 10:00:05",
        processed: 2,
      },
    ]);
    const db = seedMirror();
    const ins = db.prepare(
      `INSERT INTO channel_messages
       (message_id, channel_id, channel_name, agent, author, content, source, is_dm, is_private, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
    );
    ins.run("disc-1", "100", "general", "alpha", "Maya", "from discord", "discord", 0, 0, "2026-12-27 09:59:00");
    ins.run("disc-2", "100", "general", "alpha", "Tomas", "unanswered note", "discord", 0, 0, "2026-12-27 10:01:00");
    db.close();

    const cookie = apiMod.generateSessionToken("admin");
    const r = new NextRequest("http://localhost/api/chat/history?channel=general", {
      headers: { cookie: `karakos_session=${cookie}` },
    });
    const res = await GET(r);
    expect(res.status).toBe(200);
    const data = await res.json();
    expect(data.messages.map((m: OutMessage) => m.content)).toEqual([
      "from discord",
      "from dashboard",
      "reply to dash",
      "unanswered note",
    ]);
  });

  it("pages by stable cursor without duplicates across 50-row pages", async () => {
    const db = seedMirror();
    const ins = db.prepare(
      `INSERT INTO channel_messages
       (message_id, channel_id, channel_name, agent, author, content, source, created_at)
       VALUES (?, '100', 'general', 'alpha', 'Maya', ?, 'discord', ?)`
    );
    for (let i = 1; i <= 75; i++) {
      const mm = String(i).padStart(2, "0");
      ins.run(`p-${mm}`, `msg-${mm}`, `2026-12-27 10:${String(Math.floor(i / 60)).padStart(2, "0")}:${String(i % 60).padStart(2, "0")}`);
    }
    db.close();

    const cookie = apiMod.generateSessionToken("admin");
    const r1 = new NextRequest("http://localhost/api/chat/history?channel=general&limit=50", {
      headers: { cookie: `karakos_session=${cookie}` },
    });
    const d1 = await (await GET(r1)).json();
    expect(d1.messages.length).toBe(50);
    expect(d1.hasMore).toBe(true);
    expect(d1.nextCursor).toBeTruthy();

    const r2 = new NextRequest(
      `http://localhost/api/chat/history?channel=general&limit=50&cursor=${encodeURIComponent(d1.nextCursor)}`,
      { headers: { cookie: `karakos_session=${cookie}` } }
    );
    const d2 = await (await GET(r2)).json();
    expect(d2.messages.length).toBe(25);
    expect(d2.hasMore).toBe(false);

    const ids1 = new Set(d1.messages.map((m: OutMessage) => m.messageId));
    const ids2 = new Set(d2.messages.map((m: OutMessage) => m.messageId));
    expect(ids1.size + ids2.size).toBe(75);
    for (const id of ids2) expect(ids1.has(id)).toBe(false);
  });

  it("hides other agents, DMs, and private channels from a limited account", async () => {
    process.env.DASHBOARD_PERMISSIONS = JSON.stringify({
      limited: { pages: ["/chat", "/api/chat"], agents: ["alpha"], home: "/chat" },
    });
    const db = seedMirror();
    const ins = db.prepare(
      `INSERT INTO channel_messages
       (message_id, channel_id, channel_name, agent, author, content, source, is_dm, is_private, created_at)
       VALUES (?, ?, ?, ?, 'Maya', ?, 'discord', ?, ?, ?)`
    );
    ins.run("ok-1", "100", "general", "alpha", "allowed msg", 0, 0, "2026-12-27 10:00:00");
    ins.run("deny-agent", "100", "general", "beta", "secret beta", 0, 0, "2026-12-27 10:01:00");
    ins.run("deny-dm", "100", "general", "alpha", "secret dm", 1, 0, "2026-12-27 10:02:00");
    ins.run("deny-priv", "100", "general", "alpha", "secret private", 0, 1, "2026-12-27 10:03:00");
    db.close();

    const cookie = apiMod.generateSessionToken("limited");
    const r = new NextRequest("http://localhost/api/chat/history?channel=general", {
      headers: { cookie: `karakos_session=${cookie}` },
    });
    const data = await (await GET(r)).json();
    expect(data.messages.map((m: OutMessage) => m.content)).toEqual(["allowed msg"]);
  });
});
