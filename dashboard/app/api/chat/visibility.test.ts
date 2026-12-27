import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";
import Database from "better-sqlite3";

/** Every chat route asks visibleChannels(); here each one refuses what it does not list. */

const enqueueForAgent = vi.fn();
vi.mock("@/lib/agentEnqueue", () => ({ enqueueForAgent: (...a: unknown[]) => enqueueForAgent(...a) }));

const ENV_KEYS = ["AGENT_SERVER_DB_PATH", "DASHBOARD_PERMISSIONS", "SESSION_SECRET", "WORKSPACE_ROOT"] as const;
let saved: Record<string, string | undefined>;
let tempDir: string;
let apiMod: typeof import("@/lib/api");
let calls: Array<{ method: string; url: string; body: any }>;
let turn: { agent: string; channel_id: string };
let attachment: Record<string, unknown>;

const OVERVIEW = {
  channels: [
    { id: "100", name: "general", default_agent: "main", is_private: false },
    { id: "200", name: "secret", default_agent: "main", is_private: true },
    { id: "300", name: "elsewhere", default_agent: "other", is_private: false },
  ],
  agents: [
    { name: "main", label: "Robin", shards: ["main"] },
    { name: "other", label: "Wren", shards: ["other"] },
  ],
};
/** Private, a thread of it, a DM's, another agent's, unknown, the home id of a row without a channel. */
const HIDDEN = ["200", "201", "400", "300", "999", "0", "agent:other"];

beforeEach(async () => {
  saved = Object.fromEntries(ENV_KEYS.map((k) => [k, process.env[k]]));
  tempDir = mkdtempSync(join(tmpdir(), "karakos-chat-visibility-"));
  mkdirSync(join(tempDir, "data/attachments"), { recursive: true });
  process.env.WORKSPACE_ROOT = tempDir;
  process.env.AGENT_SERVER_DB_PATH = join(tempDir, "agent-server.db");
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  process.env.DASHBOARD_PERMISSIONS = JSON.stringify({ limited: { agents: ["main"] } });
  calls = [];
  turn = { agent: "main", channel_id: "200" };
  attachment = { url: "https://cdn.discordapp.com/attachments/1/2/a.png", agent: "main", channel_id: "200" };
  enqueueForAgent.mockReset();
  enqueueForAgent.mockResolvedValue({ status: 200, body: {} });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string | URL, init: RequestInit = {}) => {
      const url = String(input);
      const body = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
      calls.push({ method: init.method ?? "GET", url, body });
      const reply = (data: unknown) => new Response(JSON.stringify(data));
      if (url.endsWith("/chat/channels")) return reply(OVERVIEW);
      if (url.includes("/chat/turn-card?turn_id=")) return reply(turn);
      if (url.includes("/chat/turn-card")) return reply({ card: null });
      if (url.includes("/chat/attachment-url")) return reply(attachment);
      if (url.startsWith("https://cdn.discordapp.com/")) return new Response("png");
      return reply({ outcome: "stopped", stopped: true });
    })
  );
  vi.resetModules();
  apiMod = await import("@/lib/api");
});

afterEach(() => {
  vi.unstubAllGlobals();
  for (const k of ENV_KEYS) {
    if (saved[k] === undefined) delete process.env[k];
    else process.env[k] = saved[k];
  }
  rmSync(tempDir, { recursive: true, force: true });
});

function req(path: string, user = "limited", body?: unknown): NextRequest {
  const headers = { cookie: `karakos_session=${apiMod.generateSessionToken(user)}` };
  return new NextRequest(`http://localhost${path}`, body === undefined ? { headers } : {
    method: "POST",
    headers: { ...headers, "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}
const acted = () => calls.filter((c) => c.method === "POST");

describe("a limited account", () => {
  it("lists only its open channels", async () => {
    const { GET } = await import("./channels/route");
    const data = await (await GET(req("/api/chat/channels"))).json();
    expect(data.channels.map((c: { id: string }) => c.id)).toEqual(["100"]);
    expect(data.agents.map((a: { name: string }) => a.name)).toEqual(["main"]);
    const owner = await (await GET(req("/api/chat/channels", "admin"))).json();
    expect(owner.channels.map((c: { id: string }) => c.id)).toEqual(["100", "200", "300"]);
  });

  it("cannot send to a hidden channel, whatever name or agent it claims", async () => {
    const { POST } = await import("./route");
    for (const channel_id of HIDDEN) {
      const res = await POST(req("/api/chat", "limited", { channel_id, channel: "general", agent: "main", content: "x" }));
      expect(res.status, channel_id).toBe(403);
    }
    expect((await POST(req("/api/chat", "limited", { agent: "main", content: "x" }))).status).toBe(400);
    expect(enqueueForAgent).not.toHaveBeenCalled();
  });

  it("sends with the server's channel name and agent, as itself", async () => {
    const { POST } = await import("./route");
    const res = await POST(req("/api/chat", "limited", { channel_id: "100", channel: "secret", agent: "other", content: "x" }));
    expect(res.status).toBe(200);
    expect(enqueueForAgent.mock.calls[0][0]).toMatchObject({
      channel_id: "100", channel: "general", agent: "main", author: "limited", author_id: "0", mirror_to_discord: true,
    });
  });

  it("has no card of a hidden channel and needs a channel", async () => {
    const { GET } = await import("./turn-card/route");
    for (const id of HIDDEN) {
      expect((await GET(req(`/api/chat/turn-card?channel_id=${id}`))).status, id).toBe(403);
    }
    expect((await GET(req("/api/chat/turn-card?agent=main"))).status).toBe(400);
    expect(calls.some((c) => c.url.includes("/chat/turn-card"))).toBe(false);
  });

  it("cannot stop a turn that runs in a hidden channel or belongs to another agent", async () => {
    const { POST } = await import("./turn-card/stop/route");
    for (const where of [...HIDDEN.map((channel_id) => ({ agent: "main", channel_id })), { agent: "other", channel_id: "100" }]) {
      turn = where;
      const res = await POST(req("/api/chat/turn-card/stop", "limited", { turn_id: "t1", agent: "main" }));
      expect(res.status, JSON.stringify(where)).toBe(403);
    }
    expect(acted()).toHaveLength(0);
    turn = { agent: "main", channel_id: "100" };
    expect((await POST(req("/api/chat/turn-card/stop", "limited", { turn_id: "t1" }))).status).toBe(200);
    expect(acted()).toHaveLength(1);
  });

  it("gets no file of a hidden channel", async () => {
    const { GET } = await import("./file/route");
    for (const channel_id of HIDDEN) {
      attachment = { ...attachment, channel_id };
      expect((await GET(req("/api/chat/file?message_id=m1"))).status, channel_id).toBe(403);
    }
    attachment = { ...attachment, channel_id: "100", is_dm: true };
    expect((await GET(req("/api/chat/file?message_id=m1"))).status).toBe(403);
    expect((await GET(req("/api/chat/file?message_id=m1", "admin"))).status).toBe(403);
    expect(calls.some((c) => c.url.startsWith("https://cdn."))).toBe(false);
    attachment = { ...attachment, is_dm: false };
    expect((await GET(req("/api/chat/file?message_id=m1"))).status).toBe(200);
  });

  it("gets a local file only when a message it may read holds it", async () => {
    const open = join(tempDir, "data/attachments/aaaa1111-open.txt");
    const secret = join(tempDir, "data/attachments/bbbb2222-secret.txt");
    writeFileSync(open, "open");
    writeFileSync(secret, "secret");
    const db = new Database(join(tempDir, "agent-server.db"));
    db.exec("CREATE TABLE message_queue (agent TEXT, channel_id TEXT, attachments TEXT)");
    const add = db.prepare("INSERT INTO message_queue VALUES ('main', ?, ?)");
    add.run("100", JSON.stringify([{ local_path: open }]));
    add.run("200", JSON.stringify([{ local_path: secret }]));
    db.close();
    const { GET } = await import("./attachment/route");
    const get = (path: string, user?: string) => GET(req(`/api/chat/attachment?path=${encodeURIComponent(path)}`, user));
    expect((await get(open)).status).toBe(200);
    expect((await get(secret)).status).toBe(403);
    expect((await get(secret, "admin")).status).toBe(200);
  });

  it("answers no question and repeats no send in a hidden channel", async () => {
    const answer = (await import("./answer/route")).POST;
    const retry = (await import("./retry/route")).POST;
    for (const channel_id of HIDDEN) {
      expect((await answer(req("/api/chat/answer", "limited", { channel_id, ask_id: "a", index: 0 }))).status).toBe(403);
      expect((await retry(req("/api/chat/retry", "limited", { channel_id, message_id: "m" }))).status).toBe(403);
    }
    expect(acted()).toHaveLength(0);
    await answer(req("/api/chat/answer", "limited", { channel_id: "100", ask_id: "a", index: 0 }));
    expect(acted()[0].body).toMatchObject({ owner: false, user_id: "0", user_name: "limited" });
  });

  it("cannot pause an agent it may not see", async () => {
    const { POST } = await import("../agents/[name]/pause/route");
    const res = await POST(req("/api/agents/other/pause", "limited", {}), { params: Promise.resolve({ name: "other" }) });
    expect(res.status).toBe(403);
    expect(calls).toHaveLength(0);
  });
});
