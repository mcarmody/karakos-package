import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const ENV_KEYS = ["DASHBOARD_PERMISSIONS", "SESSION_SECRET"] as const;
const OVERVIEW = {
  channels: [{ id: "100", name: "general", default_agent: "alpha" }],
  agents: [{ name: "alpha" }, { name: "beta" }],
};

/** The channel list first; everything else as the test says. */
const serve = (rest: (url: string) => Response | Promise<Response>) =>
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string | URL) =>
      String(url).endsWith("/chat/channels") ? new Response(JSON.stringify(OVERVIEW)) : rest(String(url))
    )
  );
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
  process.env.DASHBOARD_PERMISSIONS = JSON.stringify({
    limited: { pages: ["/chat", "/api/chat"], agents: ["alpha"], home: "/chat" },
  });

  vi.resetModules();
  apiMod = await import("@/lib/api");
  ({ GET } = await import("./route"));
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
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
  const meta = (extra: Record<string, unknown> = {}) =>
    new Response(
      JSON.stringify({
        url: "https://cdn.discordapp.com/attachments/1/2/pic.png",
        filename: "pic.png",
        content_type: "image/png",
        agent: "alpha",
        channel_id: "100",
        ...extra,
      })
    );
  const lookup = (extra: Record<string, unknown> = {}, cdn?: () => Response) =>
    serve((url) => {
      if (url.includes("/chat/attachment-url")) return meta(extra);
      if (cdn) return cdn();
      throw new Error(`should never fetch ${url}`);
    });
  const failing = (status: number, error: string) =>
    serve(() => new Response(JSON.stringify({ error }), { status }));

  it("refuses another host returned by lookup", async () => {
    lookup({ url: "https://evil.example.com/secret.png" });
    expect((await GET(req("message_id=m1&attachment_id=a1"))).status).toBe(403);
  });

  it("refuses another channel's message", async () => {
    failing(403, "Channel mismatch");
    expect((await GET(req("message_id=m1&channel_id=999"))).status).toBe(403);
  });

  it("refuses an unknown message", async () => {
    failing(404, "Message not found");
    expect((await GET(req("message_id=does-not-exist"))).status).toBe(404);
  });

  it("refuses a direct url parameter", async () => {
    expect((await GET(req("message_id=m1&url=https://evil.example.com/x"))).status).toBe(403);
  });

  it("refuses a limited account asking for another agent's attachment", async () => {
    lookup({ agent: "beta" });
    expect((await GET(req("message_id=m2", "limited"))).status).toBe(403);
  });

  it("refuses redirects to another host", async () => {
    lookup({}, () => new Response(null, { status: 302, headers: { location: "https://evil.example.com/steal" } }));
    expect((await GET(req("message_id=m3"))).status).toBe(403);
  });

  it("proxies a valid Discord CDN image with nosniff", async () => {
    lookup({}, () => new Response(new Uint8Array([137, 80, 78, 71]), { headers: { "content-type": "image/png" } }));
    const res = await GET(req("message_id=m4"));
    expect(res.status).toBe(200);
    expect(res.headers.get("X-Content-Type-Options")).toBe("nosniff");
    expect(res.headers.get("Content-Disposition")).toContain("inline");
  });
});
