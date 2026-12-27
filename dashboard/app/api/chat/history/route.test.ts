import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mkdtempSync, readFileSync, rmSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";
import Database from "better-sqlite3";

const ENV_KEYS = ["AGENT_SERVER_DB_PATH", "DASHBOARD_PERMISSIONS", "SESSION_SECRET"] as const;
let saved: Record<string, string | undefined>;
let tempDir: string;
let db: Database.Database;
let apiMod: typeof import("@/lib/api");
let GET: typeof import("./route").GET;
let asks: unknown[];

function queueTable(): string {
  const source = readFileSync(join(__dirname, "../../../../../bin/agent-server.py"), "utf8");
  const ddl = source.match(/CREATE TABLE IF NOT EXISTS message_queue \([\s\S]*?\n\s*\)(?=\s*""")/);
  if (!ddl) throw new Error("message_queue is not where this test looks for it");
  return ddl[0];
}

const OVERVIEW = {
  channels: [
    { id: "100", name: "general", default_agent: "main", is_private: false },
    { id: "200", name: "secret", default_agent: "main", is_private: true },
  ],
  agents: [
    { name: "main", label: "Robin", shards: ["main", "main-2"] },
    { name: "other", label: "Wren", shards: ["other"] },
  ],
};

beforeEach(async () => {
  saved = Object.fromEntries(ENV_KEYS.map((k) => [k, process.env[k]]));
  tempDir = mkdtempSync(join(tmpdir(), "karakos-chat-history-test-"));
  db = new Database(join(tempDir, "agent-server.db"));
  // The server's own queue table: a column the route only imagines fails here.
  db.exec(queueTable());
  db.exec(`
    CREATE TABLE channel_messages (
      id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT UNIQUE NOT NULL, channel_id TEXT NOT NULL,
      channel_name TEXT NOT NULL, thread_parent_id TEXT, agent TEXT, author TEXT NOT NULL,
      author_id TEXT DEFAULT '0', is_bot INTEGER DEFAULT 0, webhook_id TEXT, content TEXT NOT NULL DEFAULT '',
      reply_to_id TEXT, reply_to_author TEXT, reply_to_preview TEXT, attachments TEXT, reactions TEXT,
      source TEXT NOT NULL DEFAULT 'discord', status TEXT NOT NULL DEFAULT 'sent', fail_reason TEXT,
      edited_at TEXT, deleted INTEGER DEFAULT 0, is_dm INTEGER DEFAULT 0, created_at TEXT NOT NULL
    );
    CREATE TABLE turn_cards (
      turn_id TEXT PRIMARY KEY, agent TEXT, channel_id TEXT, message_id TEXT, state_json TEXT,
      status TEXT, created_at REAL, updated_at REAL
    );
  `);
  process.env.AGENT_SERVER_DB_PATH = join(tempDir, "agent-server.db");
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  delete process.env.DASHBOARD_PERMISSIONS;
  asks = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string | URL) => {
      const url = String(input);
      if (url.endsWith("/chat/channels")) return new Response(JSON.stringify(OVERVIEW));
      if (url.includes("/chat/asks")) return new Response(JSON.stringify({ asks }));
      throw new Error(`unexpected ${url}`);
    })
  );
  vi.resetModules();
  apiMod = await import("@/lib/api");
  ({ GET } = await import("./route"));
});

afterEach(() => {
  db.close();
  vi.unstubAllGlobals();
  for (const k of ENV_KEYS) {
    if (saved[k] === undefined) delete process.env[k];
    else process.env[k] = saved[k];
  }
  rmSync(tempDir, { recursive: true, force: true });
});

function insert(table: string, row: Record<string, unknown>) {
  const cols = Object.keys(row);
  db.prepare(`INSERT INTO ${table} (${cols.join(",")}) VALUES (${cols.map((c) => "@" + c).join(",")})`).run(row);
}
const queued = (row: Record<string, unknown>) =>
  insert("message_queue", {
    agent: "main", channel: "general", channel_id: "100", author: "Sam", content: "hi",
    created_at: "2026-12-27 10:00:00", ...row,
  });
const mirrored = (row: Record<string, unknown>) =>
  insert("channel_messages", {
    channel_id: "100", channel_name: "general", agent: "main", author: "Alex", content: "hello",
    created_at: "2026-12-27 10:00:00", ...row,
  });

interface Item {
  kind: string;
  role: string;
  content: string;
  messageId: string;
  ts: string;
  status?: string;
  turnEndedAt?: string;
}

async function get(query: string, user = "admin") {
  const res = await GET(
    new NextRequest(`http://localhost/api/chat/history?${query}`, {
      headers: { cookie: `karakos_session=${apiMod.generateSessionToken(user)}` },
    })
  );
  return { status: res.status, body: await res.json() };
}
const contents = async (query = "channel_id=100", user = "admin") =>
  ((await get(query, user)).body.messages as Item[]).map((m) => m.content);

const limit = () => {
  process.env.DASHBOARD_PERMISSIONS = JSON.stringify({ limited: { agents: ["main"] } });
};

describe("GET /api/chat/history: what an account may see", () => {
  it("refuses a limited account a private channel, a thread of it, a DM and an unknown id", async () => {
    limit();
    mirrored({ message_id: "p1", channel_id: "200", channel_name: "secret", content: "private words" });
    mirrored({ message_id: "t1", channel_id: "201", channel_name: "a thread", thread_parent_id: "200", content: "thread words" });
    mirrored({ message_id: "d1", channel_id: "300", channel_name: "", agent: null, is_dm: 1, content: "dm words" });
    queued({ message_id: "q1", channel_id: "200", content: "queued private" });
    for (const id of ["200", "201", "300", "999", "agent:other"]) {
      const res = await get(`channel_id=${id}`, "limited");
      expect(res.status, id).toBe(403);
      expect(JSON.stringify(res.body)).not.toMatch(/words|queued private/);
    }
    expect((await get("channel_id=200")).status).toBe(200);
    // the empty one is the answer still to come, which the page streams into
    expect(await contents("channel_id=200")).toEqual(["private words", "queued private", ""]);
  });

  it("never shows a DM in a channel, to any account", async () => {
    mirrored({ message_id: "d1", agent: null, is_dm: 1, content: "dm words" });
    mirrored({ message_id: "m1", content: "open words" });
    expect(await contents()).toEqual(["open words"]);
    limit();
    expect(await contents("channel_id=100", "limited")).toEqual(["open words"]);
  });

  it("shows a limited account no row of an agent it may not see, nor rows without an agent elsewhere", async () => {
    limit();
    mirrored({ message_id: "m1", content: "mine" });
    mirrored({ message_id: "m2", agent: "other", content: "another agent's" });
    mirrored({ message_id: "m3", channel_id: "200", agent: null, content: "no agent, private" });
    queued({ message_id: "q1", agent: "other", content: "another agent's question", response: "its answer", processed: 2 });
    expect(await contents("channel_id=100", "limited")).toEqual(["mine"]);
    expect((await get("channel_id=200", "limited")).status).toBe(403);
  });

  it("needs a channel", async () => {
    expect((await get("agent=main")).status).toBe(400);
  });
});

describe("GET /api/chat/history: one of each", () => {
  it("shows an answer once: the queue row, its mirror row and Discord's own copy", async () => {
    queued({ message_id: "dash-1", content: "long one", response: "three parts of answer", processed: 2,
      processed_at: "2026-12-27 10:00:09", discord_response_id: "900" });
    mirrored({ message_id: "dash-1", author: "Sam", content: "long one", source: "dashboard" });
    mirrored({ message_id: "dash-1#reply", author: "Robin", is_bot: 1, source: "agent",
      content: "three parts of answer", created_at: "2026-12-27 10:00:08" });
    mirrored({ message_id: "900", author: "Robin", is_bot: 1, source: "agent",
      content: "of answer", created_at: "2026-12-27 10:00:08" });
    expect(await contents()).toEqual(["long one", "three parts of answer"]);
  });

  it("shows one answer for messages that were answered together", async () => {
    for (const [id, content] of [["a", "first"], ["b", "second"]]) {
      queued({ message_id: id, content, response: "both", processed: 2, processed_at: "2026-12-27 10:00:09" });
    }
    mirrored({ message_id: "a#reply", is_bot: 1, source: "agent", content: "both", created_at: "2026-12-27 10:00:08" });
    expect(await contents()).toEqual(["first", "second", "both"]);
  });

  it("merges Discord's messages with the queue in order, and gives the send state", async () => {
    mirrored({ message_id: "disc-1", content: "from discord", created_at: "2026-12-27 09:59:00" });
    queued({ message_id: "dash-1", content: "from here", response: "reply", processed: 2, processed_at: "2026-12-27 10:00:05" });
    mirrored({ message_id: "dash-1", content: "from here", source: "dashboard", status: "failed", fail_reason: "Discord refused it" });
    mirrored({ message_id: "disc-2", content: "unanswered", created_at: "2026-12-27 10:01:00" });
    const { body } = await get("channel_id=100");
    expect(body.messages.map((m: Item) => m.content)).toEqual(["from discord", "from here", "reply", "unanswered"]);
    expect(body.messages[1]).toMatchObject({ status: "failed", failReason: "Discord refused it" });
  });

  it("hides PASS, made-up queue texts and silent turns in a channel", async () => {
    queued({ message_id: "m1", content: "ambient", response: " PASS\n", processed: 2 });
    queued({ message_id: "beat-1", server: "local", content: "Run your checks", response: "", processed: 2 });
    queued({ message_id: "reaction:1:2:3", content: "Sam reacted", response: "", processed: 2 });
    queued({ message_id: "m2", content: "salt?", response: "PASS the salt", processed: 2, created_at: "2026-12-27 10:01:00" });
    expect(await contents()).toEqual(["ambient", "salt?", "PASS the salt"]);
  });

  it("gives each turn its card at its place, and open questions on the newest page", async () => {
    mirrored({ message_id: "m1", content: "before", created_at: "2026-12-27 10:00:00" });
    mirrored({ message_id: "m2", content: "after", created_at: "2026-12-27 10:10:00" });
    mirrored({ message_id: "card-post", author: "Robin", is_bot: 1, source: "agent", content: "", created_at: "2026-12-27 10:05:00" });
    const started = Date.parse("2026-12-27T10:05:00Z") / 1000;
    insert("turn_cards", { turn_id: "t1", agent: "main", channel_id: "100", created_at: started, updated_at: started,
      state_json: JSON.stringify({ turn_id: "t1", agent: "main", status: "done", started_at: started, items: [] }) });
    asks = [{ ask_id: "a1", kind: "ask", question: "Which?", options: ["A"], agent: "main",
      created_at: Date.parse("2026-12-27T10:20:00Z") / 1000 }];
    const { body } = await get("channel_id=100");
    expect(body.messages.map((m: Item) => m.messageId)).toEqual(["m1", "card:t1", "m2", "ask:a1"]);
  });
});

describe("GET /api/chat/history: paging", () => {
  it("pages by a stable cursor without gaps or repeats", async () => {
    for (let i = 0; i < 75; i++) {
      const second = `2026-12-27 10:0${Math.floor(i / 60)}:${String(i % 60).padStart(2, "0")}`;
      mirrored({ message_id: `p-${String(i).padStart(2, "0")}`, content: `msg-${i}`, created_at: second });
    }
    const first = (await get("channel_id=100&limit=50")).body;
    expect(first.messages).toHaveLength(50);
    expect(first.hasMore).toBe(true);
    const second = (await get(`channel_id=100&limit=50&cursor=${first.nextCursor}`)).body;
    expect(second.messages).toHaveLength(25);
    expect(second.hasMore).toBe(false);
    const ids = [...second.messages, ...first.messages].map((m: Item) => m.messageId);
    expect(new Set(ids).size).toBe(75);
  });

  it("goes on past a source that had more rows than one query takes", async () => {
    for (let i = 0; i < 40; i++) {
      mirrored({ message_id: `m-${i}`, created_at: `2026-12-27 10:00:${String(i).padStart(2, "0")}` });
    }
    queued({ message_id: "old", content: "much older", response: "", processed: 0, created_at: "2026-12-26 10:00:00" });
    const seen = new Set<string>();
    let cursor = "";
    for (let page = 0; page < 10; page++) {
      const body = (await get(`channel_id=100&limit=10${cursor ? `&cursor=${cursor}` : ""}`)).body;
      body.messages.forEach((m: Item) => seen.add(m.messageId));
      if (!body.hasMore) break;
      cursor = body.nextCursor;
    }
    expect(seen.size).toBe(42);
  });
});

describe("GET /api/chat/history: turn ends in a direct conversation", () => {
  const direct = async () => {
    const { body } = await get("channel_id=agent:other");
    return (body.messages as Item[]).filter((m) => m.role === "assistant");
  };
  const row = (extra: Record<string, unknown>) =>
    queued({ agent: "other", channel: "dashboard", channel_id: "0", server: "dashboard", ...extra });

  it("stamps a finished turn with processed_at, also a silent one", async () => {
    row({ message_id: "m1", response: "fine", processed: 2, processed_at: "2026-12-27 10:28:00" });
    row({ message_id: "m2", response: "", processed: 2, created_at: "2026-12-27 10:30:00", processed_at: "2026-12-27 10:31:00" });
    const [a, b] = await direct();
    expect(a.turnEndedAt).toBe("2026-12-27 10:28:00");
    expect(b.content).toBe("");
    expect(b.turnEndedAt).toBe("2026-12-27 10:31:00");
  });

  it("leaves a running turn unstamped and falls back to created_at for a crash", async () => {
    row({ message_id: "m1", response: "partial", processed: 1 });
    row({ message_id: "m2", response: "boom", processed: 3, created_at: "2026-12-27 09:00:00" });
    const [crashed, running] = await direct();
    expect(crashed.turnEndedAt).toBe("2026-12-27 09:00:00");
    expect(running.turnEndedAt).toBeUndefined();
  });
});
