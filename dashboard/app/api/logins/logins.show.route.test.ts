import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as crypto from "crypto";
import { mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";

// Show. The passkey check is the one place the
// WebAuthn library is mocked (a real assertion needs an authenticator); the
// challenge, binding, rate limit, key and event logic all run for real.
const FIXTURE = "logins-fixture-7f3a";

const verify = vi.hoisted(() => vi.fn());
vi.mock("@simplewebauthn/server", async (importActual) => {
  const actual = await importActual<typeof import("@simplewebauthn/server")>();
  return { ...actual, verifyAuthenticationResponse: verify };
});

let dir: string;
let apiMod: typeof import("@/lib/api");
let listRoute: typeof import("./route");
let showRoute: typeof import("./[id]/show/route");
let challengeRoute: typeof import("./[id]/show/challenge/route");
let store: typeof import("@/lib/logins/store");

const CRED = "cred-id-for-tests";
// One browser keeps one session cookie, so a user's token is minted once per test.
let tokens: Record<string, string> = {};

beforeEach(async () => {
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  process.env.DASHBOARD_USER = "alex";
  process.env.DASHBOARD_USERS = "sam:x";
  dir = mkdtempSync(join(tmpdir(), "logins-show-"));
  process.env.LOGINS_DB_PATH = join(dir, "private", "logins.db");
  process.env.LOGINS_KEY_PATH = join(dir, "key");
  process.env.PASSKEY_STORE_PATH = join(dir, "passkeys.json");
  writeFileSync(process.env.LOGINS_KEY_PATH, crypto.randomBytes(32));
  const cred = (id: string, username: string) => ({
    id, publicKey: Buffer.from("pk").toString("base64url"), counter: 0, username, deviceName: "test", createdAt: "2026-01-01T00:00:00Z", lastUsedAt: null,
  });
  writeFileSync(process.env.PASSKEY_STORE_PATH, JSON.stringify([cred(CRED, "alex"), cred("sam-cred", "sam")]));
  tokens = {};
  verify.mockReset();
  verify.mockResolvedValue({ verified: true, authenticationInfo: { newCounter: 1 } });
  vi.resetModules();
  apiMod = await import("@/lib/api");
  listRoute = await import("./route");
  showRoute = await import("./[id]/show/route");
  challengeRoute = await import("./[id]/show/challenge/route");
  store = await import("@/lib/logins/store");
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  for (const k of ["LOGINS_DB_PATH", "LOGINS_KEY_PATH", "PASSKEY_STORE_PATH"]) delete process.env[k];
  rmSync(dir, { recursive: true, force: true });
});

function req(method: string, path: string, user: string | null, body?: unknown, extra: Record<string, string> = {}): NextRequest {
  const headers = new Headers({ host: "localhost:3000" });
  if (user) headers.set("cookie", `karakos_session=${(tokens[user] ??= apiMod.generateSessionToken(user))}`);
  if (body !== undefined) headers.set("content-type", "application/json");
  for (const [k, v] of Object.entries(extra)) headers.set(k, v);
  return new NextRequest(`http://localhost${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}
const ctx = (id: string) => ({ params: Promise.resolve({ id }) });
const db = () => store.openStore();

async function created(user: string, over: Record<string, unknown> = {}) {
  const res = await listRoute.POST(
    req("POST", "/api/logins", user, { owner: user, login_url: "https://www.example.com/login", username: "household", password: FIXTURE, ...over })
  );
  expect(res.status).toBe(201);
  return (await res.json()).login as { id: string };
}

const challenge = (id: string, user = "alex", extra: Record<string, string> = {}) =>
  challengeRoute.POST(req("POST", `/api/logins/${id}/show/challenge`, user, {}, extra), ctx(id));
const show = (id: string, body: unknown, user = "alex", extra: Record<string, string> = {}) =>
  showRoute.POST(req("POST", `/api/logins/${id}/show`, user, body, extra), ctx(id));
const assertion = (id = CRED) => ({ id, rawId: id, type: "public-key", response: {}, clientExtensionResults: {} });
const handleFor = async (id: string, user = "alex") => (await (await challenge(id, user)).json()).handle as string;
const showEvents = () => db().prepare("SELECT * FROM login_events WHERE kind = 'show'").all() as Array<Record<string, unknown>>;

describe("challenge", () => {
  it("returns a fresh challenge with user verification required, limited to the account's own passkeys", async () => {
    const row = await created("alex");
    const res = await challenge(row.id);
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
    const body = await res.json();
    expect(typeof body.handle).toBe("string");
    expect(body.options.userVerification).toBe("required");
    expect(body.options.allowCredentials.map((c: { id: string }) => c.id)).toEqual([CRED]);
    const again = await (await challenge(row.id)).json();
    expect(again.options.challenge).not.toBe(body.options.challenge);
  });

  it("is 409 no-passkey when the account has none, 401 with no session, 404 for others' rows", async () => {
    const row = await created("sam");
    writeFileSync(process.env.PASSKEY_STORE_PATH!, "[]");
    const none = await challenge(row.id, "sam");
    expect(none.status).toBe(409);
    expect(await none.json()).toEqual({ error: "no-passkey" });
    const mine = await created("alex");
    expect((await challengeRoute.POST(req("POST", `/api/logins/${mine.id}/show/challenge`, null, {}), ctx(mine.id))).status).toBe(401);
    expect((await challenge(mine.id, "sam")).status).toBe(404);
    expect((await challenge(mine.id, "guest")).status).toBe(404);
  });
});

describe("show", () => {
  it("succeeds with a good assertion: the password, no-store, and a show event written", async () => {
    const row = await created("alex");
    const handle = await handleFor(row.id);
    const res = await show(row.id, { handle, response: assertion() });
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(await res.json()).toEqual({ password: FIXTURE });
    expect(showEvents()).toHaveLength(1);
    expect(showEvents()[0]).toMatchObject({ login_id: row.id, principal_or_agent: "alex", state: "shown", errand_id: null });
    expect(verify).toHaveBeenCalledTimes(1);
    expect(verify.mock.calls[0][0]).toMatchObject({ requireUserVerification: true });
  });

  it("is 403 verification-failed with no assertion, a malformed body, or an unknown handle", async () => {
    const row = await created("alex");
    const handle = await handleFor(row.id);
    for (const body of [{}, { handle }, { response: assertion() }, { handle, response: {} }, { handle: "nope", response: assertion() }]) {
      const res = await show(row.id, body);
      expect(res.status).toBe(403);
      expect(await res.json()).toEqual({ error: "verification-failed" });
    }
    expect(verify).not.toHaveBeenCalled();
    expect(showEvents()).toHaveLength(0);
  });

  it("is 403 for a bad assertion (the library throws, or says not verified) and for another account's passkey", async () => {
    const row = await created("alex");
    verify.mockRejectedValueOnce(new Error("bad signature"));
    expect((await show(row.id, { handle: await handleFor(row.id), response: assertion() })).status).toBe(403);
    verify.mockResolvedValueOnce({ verified: false });
    expect((await show(row.id, { handle: await handleFor(row.id), response: assertion() })).status).toBe(403);
    const other = await show(row.id, { handle: await handleFor(row.id), response: assertion("sam-cred") });
    expect(other.status).toBe(403);
    expect((await show(row.id, { handle: await handleFor(row.id), response: assertion("unknown-cred") })).status).toBe(403);
    expect(showEvents()).toHaveLength(0);
  });

  it("refuses a reused challenge, even after a failed attempt consumed it", async () => {
    const row = await created("alex");
    const handle = await handleFor(row.id);
    expect((await show(row.id, { handle, response: assertion() })).status).toBe(200);
    expect((await show(row.id, { handle, response: assertion() })).status).toBe(403);
    const burned = await handleFor(row.id);
    verify.mockRejectedValueOnce(new Error("nope"));
    expect((await show(row.id, { handle: burned, response: assertion() })).status).toBe(403);
    expect((await show(row.id, { handle: burned, response: assertion() })).status).toBe(403);
    expect(showEvents()).toHaveLength(1);
  });

  it("refuses a challenge after two minutes, one for another login and one from another session", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const row = await created("alex");
    const other = await created("alex", { login_url: "https://other.example.org" });
    const old = await handleFor(row.id);
    vi.setSystemTime(Date.now() + 2 * 60 * 1000 + 1000);
    expect((await show(row.id, { handle: old, response: assertion() })).status).toBe(403);
    const fresh = await handleFor(row.id);
    vi.setSystemTime(Date.now() + 119 * 1000);
    expect((await show(row.id, { handle: fresh, response: assertion() })).status).toBe(200);
    expect((await show(other.id, { handle: await handleFor(row.id), response: assertion() })).status).toBe(403);
    // Another session of the same user: a token minted later differs from the one the challenge was bound to.
    const handle = await handleFor(row.id);
    vi.setSystemTime(Date.now() + 5000);
    const second = `karakos_session=${apiMod.generateSessionToken("alex")}`;
    expect((await show(row.id, { handle, response: assertion() }, "alex", { cookie: second })).status).toBe(403);
  });

  it("rate limits at 10 shows an hour per login; the 11th is 429, and the hour expires", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const row = await created("alex");
    const other = await created("alex", { login_url: "https://other.example.org" });
    for (let i = 0; i < 10; i++) {
      expect((await show(row.id, { handle: await handleFor(row.id), response: assertion() })).status).toBe(200);
    }
    const limited = await show(row.id, { handle: await handleFor(row.id), response: assertion() });
    expect(limited.status).toBe(429);
    expect(showEvents()).toHaveLength(10);
    expect((await show(other.id, { handle: await handleFor(other.id), response: assertion() })).status).toBe(200);
    vi.setSystemTime(Date.now() + 3601 * 1000);
    expect((await show(row.id, { handle: await handleFor(row.id), response: assertion() })).status).toBe(200);
  });

  it("is 404 for another principal's row and a bad id, and 401 with no session", async () => {
    const row = await created("alex");
    const handle = await handleFor(row.id);
    expect((await show(row.id, { handle, response: assertion() }, "sam")).status).toBe(404);
    expect((await show("zz", { handle, response: assertion() })).status).toBe(404);
    expect((await showRoute.POST(req("POST", `/api/logins/${row.id}/show`, null, {}), ctx(row.id))).status).toBe(401);
    expect(verify).not.toHaveBeenCalled();
    expect(showEvents()).toHaveLength(0);
  });

  it("is 503 key-unavailable when the key is gone, and writes no show event", async () => {
    const row = await created("alex");
    rmSync(process.env.LOGINS_KEY_PATH!);
    const res = await show(row.id, { handle: await handleFor(row.id), response: assertion() });
    expect(res.status).toBe(503);
    expect(await res.text()).not.toContain(FIXTURE);
    expect(showEvents()).toHaveLength(0);
  });
});

describe("relying party", () => {
  const away = { host: "198.51.100.7:3000" };

  it("uses localhost when nothing is set, and says passkeys need HTTPS anywhere else", async () => {
    const row = await created("alex");
    expect((await (await challenge(row.id)).json()).options.rpId).toBe("localhost");
    for (const extra of [away, { origin: "https://dashboard.example.com" }]) {
      const res = await challenge(row.id, "alex", extra);
      expect(res.status).toBe(409);
      expect(await res.json()).toEqual({ error: "passkeys-need-https" });
    }
    const res = await show(row.id, { handle: await handleFor(row.id), response: assertion() }, "alex", away);
    expect(res.status).toBe(409);
    expect(verify).not.toHaveBeenCalled();
    expect(showEvents()).toHaveLength(0);
  });

  it("uses PASSKEY_RP_ID and PASSKEY_ORIGINS when set", async () => {
    process.env.PASSKEY_RP_ID = "dashboard.example.com";
    try {
      const row = await created("alex");
      const body = await (await challenge(row.id, "alex", away)).json();
      expect(body.options.rpId).toBe("dashboard.example.com");
      expect((await show(row.id, { handle: body.handle, response: assertion() }, "alex", away)).status).toBe(200);
      expect(verify.mock.calls[0][0]).toMatchObject({ expectedRPID: "dashboard.example.com", expectedOrigin: ["https://dashboard.example.com"] });
      process.env.PASSKEY_ORIGINS = "https://a.example.com, https://b.example.com";
      expect((await show(row.id, { handle: await handleFor(row.id), response: assertion() })).status).toBe(200);
      expect(verify.mock.calls[1][0].expectedOrigin).toEqual(["https://a.example.com", "https://b.example.com"]);
    } finally {
      delete process.env.PASSKEY_RP_ID;
      delete process.env.PASSKEY_ORIGINS;
    }
  });
});

describe("no secret reaches the console", () => {
  it("creating, challenging, showing and failing print nothing containing the fixture", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m).mockImplementation(() => {}));
    const row = await created("alex", { notes: FIXTURE });
    expect((await show(row.id, { handle: await handleFor(row.id), response: assertion() })).status).toBe(200);
    verify.mockRejectedValueOnce(new Error("bad"));
    await show(row.id, { handle: await handleFor(row.id), response: assertion() });
    await show(row.id, { handle: "x", response: assertion(), password: FIXTURE });
    rmSync(process.env.LOGINS_KEY_PATH!);
    await show(row.id, { handle: await handleFor(row.id), response: assertion() });
    const seen = spies.flatMap((s) => s.mock.calls).map((c) => c.map(String).join(" ")).join("\n");
    expect(seen).not.toContain(FIXTURE);
  });
});
