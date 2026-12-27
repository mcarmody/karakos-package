import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

/**
 * The browser names a channel; the agent is the one the server gives it
 * (see visibility.test.ts for what a limited account may name).
 */

const enqueueForAgent = vi.fn();
vi.mock("@/lib/agentEnqueue", () => ({ enqueueForAgent: (...args: unknown[]) => enqueueForAgent(...args) }));

const OVERVIEW = {
  channels: [{ id: "100", name: "general", default_agent: "alpha" }],
  agents: [
    { name: "alpha", label: "Alpha", shards: ["alpha"] },
    { name: "beta", label: "Beta", shards: ["beta"] },
  ],
};

let apiMod: typeof import("@/lib/api");
let POST: typeof import("./route").POST;

beforeEach(async () => {
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  enqueueForAgent.mockReset();
  enqueueForAgent.mockResolvedValue({ status: 200, body: { ok: true }, via: "http://broker" });
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(OVERVIEW))));
  vi.resetModules();
  apiMod = await import("@/lib/api");
  ({ POST } = await import("./route"));
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function req(body: Record<string, unknown>, cookie?: string): NextRequest {
  const headers = new Headers({ "content-type": "application/json" });
  if (cookie) headers.set("cookie", `karakos_session=${cookie}`);
  return new NextRequest("http://localhost/api/chat", {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  });
}

const send = (body: Record<string, unknown>) => POST(req(body, apiMod.generateSessionToken("tester")));

describe("POST /api/chat", () => {
  it("sends a channel's message to the channel's agent", async () => {
    const res = await send({ channel_id: "100", content: "hi" });
    expect(res.status).toBe(200);
    expect(enqueueForAgent.mock.calls[0][0]).toMatchObject({
      agent: "alpha", channel: "general", channel_id: "100", mirror_to_discord: true,
    });
  });

  it("keeps a direct conversation with an agent without a channel out of Discord", async () => {
    const res = await send({ channel_id: "agent:beta", content: "hi" });
    expect(res.status).toBe(200);
    expect(enqueueForAgent.mock.calls[0][0]).toMatchObject({
      agent: "beta", channel: "dashboard", channel_id: "0", mirror_to_discord: false,
    });
  });

  it("rejects a missing channel or content before ever touching the broker", async () => {
    expect((await send({ channel_id: "100" })).status).toBe(400);
    expect((await send({ agent: "alpha", content: "hi" })).status).toBe(400);
    expect(enqueueForAgent).not.toHaveBeenCalled();
  });

  it("401s an unauthenticated caller", async () => {
    const res = await POST(req({ channel_id: "100", content: "hi" }));
    expect(res.status).toBe(401);
    expect(enqueueForAgent).not.toHaveBeenCalled();
  });
});
