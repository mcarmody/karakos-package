import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const agentFetchMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, agentFetch: agentFetchMock };
});

let GET: typeof import("./route").GET;
let POST: typeof import("../recall-preview/route").POST;
let sign: typeof import("@/lib/api").generateSessionToken;

const req = (path: string, user?: string, body?: string) =>
  new NextRequest(`http://localhost/api/memory/${path}`, {
    method: body === undefined ? "GET" : "POST",
    body,
    headers: user ? { cookie: `karakos_session=${sign(user)}` } : {},
  });
const restrict = () => {
  process.env.DASHBOARD_PERMISSIONS = JSON.stringify({ guest: { pages: ["chat"], agents: ["main"] } });
};

beforeEach(async () => {
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  agentFetchMock.mockReset();
  agentFetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ results: [] }) });
  ({ GET } = await import("./route"));
  ({ POST } = await import("../recall-preview/route"));
  ({ generateSessionToken: sign } = await import("@/lib/api"));
});
afterEach(() => {
  delete process.env.DASHBOARD_PERMISSIONS;
});

describe("the map and the recall preview proxies", () => {
  it("are 401 without a session", async () => {
    expect((await GET(req("map"))).status).toBe(401);
    expect((await POST(req("recall-preview", undefined, '{"message":"hi"}'))).status).toBe(401);
    expect(agentFetchMock).not.toHaveBeenCalled();
  });

  it("are 403 for a restricted account, so it sees no fact and no count", async () => {
    restrict();
    expect((await GET(req("map", "guest"))).status).toBe(403);
    expect((await POST(req("recall-preview", "guest", '{"message":"hi"}'))).status).toBe(403);
    expect(agentFetchMock).not.toHaveBeenCalled();
  });

  it("ask for the same view as the list once signed in", async () => {
    await GET(req("map", "owner"));
    expect(agentFetchMock.mock.calls[0][0]).toBe("/graph/map?include_private=1");
    await POST(req("recall-preview", "owner", '{"message":"hi","include_private":false}'));
    const [path, init] = agentFetchMock.mock.calls[1];
    expect(path).toBe("/graph/recall-preview");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ message: "hi", include_private: true });
  });

  it("refuses a body without a message", async () => {
    for (const body of ["not json", "{}", '{"message":5}', JSON.stringify({ message: "x".repeat(2001) })]) {
      expect((await POST(req("recall-preview", "owner", body))).status).toBe(400);
    }
    expect(agentFetchMock).not.toHaveBeenCalled();
  });
});
