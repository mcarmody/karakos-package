import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as crypto from "crypto";
import { mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";
import type { PendingAsk } from "@/lib/asks";

// The ask routes under /api/logins and a save that closes its ask.
// The ask files are mocked; the only password is the marked fixture string.
const FIXTURE = "logins-fixture-7f3a";

vi.mock("@/lib/asks", async () => {
  const actual = await vi.importActual<typeof import("@/lib/asks")>("@/lib/asks");
  return { ...actual, fetchPendingAsks: vi.fn(), resolveAsk: vi.fn() };
});
let dir: string;
let apiMod: typeof import("@/lib/api");
let asksLib: typeof import("@/lib/asks");
let listRoute: typeof import("./route");
let idRoute: typeof import("./[id]/route");
let countRoute: typeof import("./asks/route");
let askRoute: typeof import("./asks/[askId]/route");

const ask = (id: string, over: Record<string, string> = {}): PendingAsk => ({
  id,
  created_at: 1,
  login: {
    state: "no_login",
    site_key: "club-example-invalid",
    site_name: "Example Club",
    sign_in_url: "https://club.example.invalid/login",
    account: `${FIXTURE}@example.invalid`,
    for_principal: "alex",
    errand_title: "Membership renewal",
    ...over,
  },
});

beforeEach(async () => {
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  process.env.DASHBOARD_USER = "alex";
  process.env.DASHBOARD_USERS = "sam:x";
  dir = mkdtempSync(join(tmpdir(), "logins-asks-route-"));
  process.env.LOGINS_DB_PATH = join(dir, "private", "logins.db");
  process.env.LOGINS_KEY_PATH = join(dir, "key");
  writeFileSync(process.env.LOGINS_KEY_PATH, crypto.randomBytes(32));
  vi.resetModules();
  apiMod = await import("@/lib/api");
  asksLib = await import("@/lib/asks");
  listRoute = await import("./route");
  idRoute = await import("./[id]/route");
  countRoute = await import("./asks/route");
  askRoute = await import("./asks/[askId]/route");
  vi.mocked(asksLib.fetchPendingAsks).mockResolvedValue({ asks: [] });
  vi.mocked(asksLib.resolveAsk).mockResolvedValue(true);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  for (const k of ["LOGINS_DB_PATH", "LOGINS_KEY_PATH"]) delete process.env[k];
  rmSync(dir, { recursive: true, force: true });
});

function req(method: string, path: string, user: string | null, body?: unknown): NextRequest {
  const headers = new Headers();
  if (user) headers.set("cookie", `karakos_session=${apiMod.generateSessionToken(user)}`);
  if (body !== undefined) headers.set("content-type", "application/json");
  return new NextRequest(`http://localhost${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
}

const flush = () => new Promise((r) => setTimeout(r, 20));
const save = (user: string, over: Record<string, unknown> = {}) =>
  listRoute.POST(
    req("POST", "/api/logins", user, {
      owner: user,
      login_url: "https://club.example.invalid/login",
      username: `${FIXTURE}@example.invalid`,
      password: FIXTURE,
      ...over,
    })
  );

describe("GET /api/logins/asks", () => {
  it("counts the login asks for the caller or for both", async () => {
    vi.mocked(asksLib.fetchPendingAsks).mockResolvedValue({
      asks: [ask("ask-000001"), ask("ask-000002", { for_principal: "sam" }), ask("ask-000003", { for_principal: "both" })]
    });
    const res = await countRoute.GET(req("GET", "/api/logins/asks", "alex"));
    expect(await res.json()).toEqual({ count: 2 });
    const sam = await countRoute.GET(req("GET", "/api/logins/asks", "sam"));
    expect(await sam.json()).toEqual({ count: 2 });
  });

  it("?list=1 answers the requests, and count is always their length", async () => {
    vi.mocked(asksLib.fetchPendingAsks).mockResolvedValue({
      asks: [
        ask("ask-000001"),
        ask("ask-000002", { for_principal: "sam" }),
        ask("ask-000003", { for_principal: "both", state: "locked", login_id: "login-c" }),
        { ...ask("ask-000004"), login: undefined },
      ]
    });
    const alex = await (await countRoute.GET(req("GET", "/api/logins/asks?list=1", "alex"))).json();
    expect(alex.count).toBe(alex.requests.length);
    expect(alex.requests.map((r: { id: string }) => r.id).sort()).toEqual(["ask-000001", "ask-000003"]);
    expect(JSON.stringify(alex)).not.toContain("example.invalid");
    expect(JSON.stringify(alex)).not.toContain("sign_in_url");
    const sam = await (await countRoute.GET(req("GET", "/api/logins/asks?list=1", "sam"))).json();
    expect(sam.count).toBe(sam.requests.length);
    expect(sam.requests.map((r: { id: string }) => r.id).sort()).toEqual(["ask-000002", "ask-000003"]);
    vi.mocked(asksLib.fetchPendingAsks).mockResolvedValue({ asks: [] });
    expect(await (await countRoute.GET(req("GET", "/api/logins/asks?list=1", "alex"))).json()).toEqual({ count: 0, requests: [] });
    expect(await (await countRoute.GET(req("GET", "/api/logins/asks", "alex"))).json()).toEqual({ count: 0 });
  });

  it("is 401 without a session and 404 for someone who is neither principal", async () => {
    expect((await countRoute.GET(req("GET", "/api/logins/asks", null))).status).toBe(401);
    expect((await countRoute.GET(req("GET", "/api/logins/asks", "guest"))).status).toBe(404);
  });
});

describe("GET /api/logins/asks/<askId>", () => {
  const ctx = (askId: string) => ({ params: Promise.resolve({ askId }) });
  const get = (user: string, id: string) => askRoute.GET(req("GET", `/api/logins/asks/${id}`, user), ctx(id));

  it("gives the Save sheet what it needs and nothing else", async () => {
    vi.mocked(asksLib.fetchPendingAsks).mockResolvedValue({ asks: [ask("ask-000001")] });
    const text = await (await get("alex", "ask-000001")).text();
    const body = JSON.parse(text);
    expect(body.state).toBe("pending");
    expect(body.ask).toMatchObject({ site_name: "Example Club", sign_in_url: "https://club.example.invalid/login", errand_title: "Membership renewal", for: "me" });
    expect(text).not.toContain("created_at");
  });

  it("tells the other principal only the site and the name", async () => {
    vi.mocked(asksLib.fetchPendingAsks).mockResolvedValue({ asks: [ask("ask-000001", { for_principal: "sam" })] });
    const text = await (await get("alex", "ask-000001")).text();
    expect(JSON.parse(text)).toEqual({ state: "other", name: "Sam", site_name: "Example Club" });
    expect(text).not.toContain("example.invalid");
  });

  it("reads a cancelled, resolved, unknown or malformed id as gone", async () => {
    expect(await (await get("alex", "ask-0000aa")).json()).toEqual({ state: "gone" });
    expect(await (await get("alex", "nope")).json()).toEqual({ state: "gone" });
    expect(asksLib.fetchPendingAsks).toHaveBeenCalledTimes(1);
  });
});

describe("a save from an ask closes it", () => {
  beforeEach(() => {
    vi.mocked(asksLib.fetchPendingAsks).mockResolvedValue({ asks: [ask("ask-000001")] });
  });

  it("calls resolve once, with the note, after the login is stored", async () => {
    const res = await save("alex", { owner: "alex", ask_id: "ask-000001" });
    expect(res.status).toBe(201);
    await flush();
    expect(asksLib.resolveAsk).toHaveBeenCalledTimes(1);
    const [id, note] = vi.mocked(asksLib.resolveAsk).mock.calls[0];
    expect([id, note]).toEqual(["ask-000001", "Alex saved the Example Club login"]);
  });

  it("still saves when the resolve fails or throws", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    vi.mocked(asksLib.resolveAsk).mockResolvedValueOnce(false);
    expect((await save("alex", { owner: "alex", ask_id: "ask-000001" })).status).toBe(201);
    vi.mocked(asksLib.resolveAsk).mockRejectedValueOnce(new Error("down"));
    expect((await save("alex", { owner: "alex", username: "second", ask_id: "ask-000001" })).status).toBe(201);
    await flush();
    const list = await (await listRoute.GET(req("GET", "/api/logins", "alex"))).json();
    expect(list.logins).toHaveLength(2);
  });

  it("resolves nothing when no ask id comes, or the ask names another site", async () => {
    await save("alex", { owner: "alex" });
    await save("alex", { owner: "alex", login_url: "https://shop.example.invalid/login", ask_id: "ask-000001" });
    await flush();
    expect(asksLib.resolveAsk).not.toHaveBeenCalled();
  });

  it("refuses a malformed ask id before saving anything", async () => {
    const res = await save("alex", { owner: "alex", ask_id: "../../x" });
    expect(res.status).toBe(400);
    const list = await (await listRoute.GET(req("GET", "/api/logins", "alex"))).json();
    expect(list.logins).toHaveLength(0);
  });

  it("closes the ask when a replaced password comes with its id, and not on a save that failed", async () => {
    const first = await (await save("alex", { owner: "alex" })).json();
    const dup = await save("alex", { owner: "alex", ask_id: "ask-000001" });
    expect(dup.status).toBe(409);
    await flush();
    expect(asksLib.resolveAsk).not.toHaveBeenCalled();
    const res = await idRoute.PATCH(
      req("PATCH", `/api/logins/${first.login.id}`, "alex", { password: "logins-fixture-7f3a-new", ask_id: "ask-000001" }),
      { params: Promise.resolve({ id: first.login.id }) }
    );
    expect(res.status).toBe(200);
    await flush();
    expect(asksLib.resolveAsk).toHaveBeenCalledTimes(1);
  });
});
