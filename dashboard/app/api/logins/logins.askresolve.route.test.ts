import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as crypto from "crypto";
import { mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";

// "It's right, try again" and "Try again" resolve the login ask.
// resolveForSave is mocked (ASK_ID_RE stays real); the relay fetch is stubbed.
const FIXTURE = "logins-fixture-7f3a";
const ASK = "ask-abc123";

const resolveForSave = vi.fn(async (_args: { principal: string; askId: string; siteKey: string; action?: string }) => "resolved" as const);
vi.mock("@/lib/logins/asks", async (orig) => {
  const real = await orig<typeof import("@/lib/logins/asks")>();
  return { ...real, resolveForSave: (a: { principal: string; askId: string; siteKey: string; action?: string }) => resolveForSave(a) };
});

let dir: string;
let apiMod: typeof import("@/lib/api");
let listRoute: typeof import("./route");
let idRoute: typeof import("./[id]/route");
let tryRoute: typeof import("./[id]/try/route");
let store: typeof import("@/lib/logins/store");

beforeEach(async () => {
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  process.env.DASHBOARD_USER = "alex";
  process.env.DASHBOARD_USERS = "sam:x";
  dir = mkdtempSync(join(tmpdir(), "logins-askresolve-"));
  process.env.LOGINS_DB_PATH = join(dir, "private", "logins.db");
  process.env.LOGINS_KEY_PATH = join(dir, "key");
  writeFileSync(process.env.LOGINS_KEY_PATH, crypto.randomBytes(32));
  resolveForSave.mockClear();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ errand_id: "availability-probe", step: null }), { status: 200 })));
  vi.resetModules();
  apiMod = await import("@/lib/api");
  listRoute = await import("./route");
  idRoute = await import("./[id]/route");
  tryRoute = await import("./[id]/try/route");
  store = await import("@/lib/logins/store");
});

afterEach(() => {
  vi.unstubAllGlobals();
  for (const k of ["LOGINS_DB_PATH", "LOGINS_KEY_PATH"]) delete process.env[k];
  rmSync(dir, { recursive: true, force: true });
});

function req(method: string, path: string, user: string, body?: unknown): NextRequest {
  const headers = new Headers({ cookie: `karakos_session=${apiMod.generateSessionToken(user)}` });
  if (body !== undefined) headers.set("content-type", "application/json");
  return new NextRequest(`http://localhost${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

const ctx = (id: string) => ({ params: Promise.resolve({ id }) });

async function created(user: string) {
  const res = await listRoute.POST(
    req("POST", "/api/logins", user, {
      owner: user,
      login_url: "https://www.example.com/login",
      username: "household",
      password: FIXTURE,
    })
  );
  expect(res.status).toBe(201);
  return (await res.json()).login as { id: string; site_key: string };
}

const pause = (id: string) =>
  store.openStore().prepare("UPDATE logins SET paused = 1, paused_reason = 'login failed' WHERE id = ?").run(id);
const pausedOf = (id: string) =>
  (store.openStore().prepare("SELECT paused FROM logins WHERE id = ?").get(id) as { paused: number }).paused;

describe("POST /api/logins/<id>/try with ask_id", () => {
  it("202s and resolves the ask once, for this principal and the login's site", async () => {
    const row = await created("alex");
    pause(row.id);
    const res = await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", { ask_id: ASK }), ctx(row.id));
    expect(res.status).toBe(202);
    expect(typeof (await res.json()).run).toBe("string");
    expect(pausedOf(row.id)).toBe(0);
    expect(resolveForSave).toHaveBeenCalledTimes(1);
    expect(resolveForSave).toHaveBeenCalledWith({ principal: "alex", askId: ASK, siteKey: row.site_key, action: "retry" });
  });

  it("resolves nothing for an empty body, an empty object or a malformed ask id", async () => {
    const row = await created("alex");
    for (const body of [undefined, {}, { ask_id: "../x" }, { ask_id: 7 }]) {
      const res = await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", body), ctx(row.id));
      expect(res.status).toBe(202);
    }
    expect(resolveForSave).not.toHaveBeenCalled();
  });

  it("resolves nothing when the login is not visible to the caller", async () => {
    const row = await created("sam");
    const res = await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", { ask_id: ASK }), ctx(row.id));
    expect(res.status).toBe(404);
    expect(resolveForSave).not.toHaveBeenCalled();
  });
});

describe("PATCH /api/logins/<id> with ask_id", () => {
  it("resolves the ask once when a pause is cleared", async () => {
    const row = await created("alex");
    pause(row.id);
    const res = await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { paused: false, ask_id: ASK }), ctx(row.id));
    expect(res.status).toBe(200);
    expect(pausedOf(row.id)).toBe(0);
    expect(resolveForSave).toHaveBeenCalledTimes(1);
    expect(resolveForSave).toHaveBeenCalledWith({ principal: "alex", askId: ASK, siteKey: row.site_key, action: "retry" });
  });

  it("does not resolve for another field, or without an ask_id", async () => {
    const row = await created("alex");
    const a = await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { agent_use: true, ask_id: ASK }), ctx(row.id));
    expect(a.status).toBe(200);
    pause(row.id);
    const b = await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { paused: false }), ctx(row.id));
    expect(b.status).toBe(200);
    expect(resolveForSave).not.toHaveBeenCalled();
  });

  it("still resolves on a password save, and refuses a malformed ask_id", async () => {
    const row = await created("alex");
    const ok = await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { password: "new-pw-9", ask_id: ASK }), ctx(row.id));
    expect(ok.status).toBe(200);
    expect(resolveForSave).toHaveBeenCalledTimes(1);
    expect(resolveForSave).toHaveBeenCalledWith({ principal: "alex", askId: ASK, siteKey: row.site_key, action: "saved" });
    const bad = await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { paused: false, ask_id: "../x" }), ctx(row.id));
    expect(bad.status).toBe(400);
    expect(resolveForSave).toHaveBeenCalledTimes(1);
  });
});
