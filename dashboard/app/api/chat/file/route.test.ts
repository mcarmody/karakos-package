import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const ENV_KEYS = ["DASHBOARD_PERMISSIONS", "SESSION_SECRET", "AGENT_SERVER_URL"] as const;
let saved: Record<string, string | undefined>;
let apiMod: typeof import("@/lib/api");
let GET: typeof import("./route").GET;

beforeEach(async () => {
  saved = {};
  for (const k of ENV_KEYS) {
    saved[k] = process.env[k];
    delete process.env[k];
  }
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  process.env.AGENT_SERVER_URL = "http://127.0.0.1:9999";
  process.env.DASHBOARD_PERMISSIONS = JSON.stringify({
    limited: { pages: ["/chat", "/api/chat"], agents: ["alpha"], home: "/chat" },
  });

  vi.resetModules();
  apiMod = await import("@/lib/api");
  ({ GET } = await import("./route"));
});

afterEach(() => {
  vi.restoreAllMocks();
  for (const k of ENV_KEYS) {
    if (saved[k] === undefined) delete process.env[k];
    else process.env[k] = saved[k];
  }
});

function req(query: string, user = "admin"): NextRequest {
  const cookie = apiMod.generateSessionToken(user);
  return new NextRequest(`http://localhost/api/chat/file?${query}`, {
    headers: { cookie: `karakos_session=${cookie}` },
  });
}

describe("GET /api/chat/file — security boundaries", () => {
  it("refuses another host returned by lookup", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL) => {
        if (String(url).includes("/chat/attachment-url")) {
          return new Response(
            JSON.stringify({
              url: "https://evil.example.com/secret.png",
              filename: "secret.png",
              content_type: "image/png",
              agent: "alpha",
            }),
            { status: 200 }
          );
        }
        throw new Error(`should never fetch ${String(url)}`);
      })
    );
    const res = await GET(req("message_id=m1&attachment_id=a1"));
    expect(res.status).toBe(403);
  });

  it("refuses another channel's message", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ error: "Channel mismatch" }), { status: 403 }))
    );
    const res = await GET(req("message_id=m1&channel_id=999"));
    expect(res.status).toBe(403);
  });

  it("refuses an unknown message", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ error: "Message not found" }), { status: 404 }))
    );
    const res = await GET(req("message_id=does-not-exist"));
    expect(res.status).toBe(404);
  });

  it("refuses a direct url parameter", async () => {
    const res = await GET(req("message_id=m1&url=https://evil.example.com/x"));
    expect(res.status).toBe(403);
  });

  it("refuses a limited account asking for another agent's or DM attachment", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            url: "https://cdn.discordapp.com/attachments/1/2/pic.png",
            filename: "pic.png",
            content_type: "image/png",
            agent: "beta",
            is_dm: false,
          }),
          { status: 200 }
        )
      )
    );
    const res = await GET(req("message_id=m2", "limited"));
    expect(res.status).toBe(403);
  });

  it("refuses redirects to another host", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL) => {
        if (String(url).includes("/chat/attachment-url")) {
          return new Response(
            JSON.stringify({
              url: "https://cdn.discordapp.com/attachments/1/2/pic.png",
              filename: "pic.png",
              content_type: "image/png",
              agent: "alpha",
            }),
            { status: 200 }
          );
        }
        return new Response(null, {
          status: 302,
          headers: { location: "https://evil.example.com/steal" },
        });
      })
    );
    const res = await GET(req("message_id=m3"));
    expect(res.status).toBe(403);
  });

  it("proxies a valid Discord CDN image with nosniff", async () => {
    const pngBytes = new Uint8Array([137, 80, 78, 71]);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL) => {
        if (String(url).includes("/chat/attachment-url")) {
          return new Response(
            JSON.stringify({
              url: "https://cdn.discordapp.com/attachments/1/2/plant.png",
              filename: "plant.png",
              content_type: "image/png",
              agent: "alpha",
            }),
            { status: 200 }
          );
        }
        return new Response(pngBytes, {
          status: 200,
          headers: { "content-type": "image/png" },
        });
      })
    );
    const res = await GET(req("message_id=m4"));
    expect(res.status).toBe(200);
    expect(res.headers.get("X-Content-Type-Options")).toBe("nosniff");
    expect(res.headers.get("Content-Disposition")).toContain("inline");
  });
});
