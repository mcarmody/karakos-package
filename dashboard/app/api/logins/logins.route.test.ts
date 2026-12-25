import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as crypto from "crypto";
import { existsSync, readFileSync, rmSync, mkdtempSync, statSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";

// Middleware is not run for the principal routes; the
// tests send a session cookie, as the browser does. The only password anywhere
// in this file is the marked fixture string below.
const FIXTURE = "logins-fixture-7f3a";
const TOKEN = "release-token-for-tests";
const HOST = "127.0.0.1:3000";

let dir: string;
let apiMod: typeof import("@/lib/api");
let listRoute: typeof import("./route");
let idRoute: typeof import("./[id]/route");
let releaseRoute: typeof import("./release/route");
let keyBytes: Buffer;
let store: typeof import("@/lib/logins/store");

beforeEach(async () => {
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  process.env.DASHBOARD_USER = "alex";
  process.env.DASHBOARD_USERS = "sam:x";
  dir = mkdtempSync(join(tmpdir(), "logins-route-"));
  process.env.LOGINS_DB_PATH = join(dir, "private", "logins.db");
  process.env.LOGINS_KEY_PATH = join(dir, "key");
  process.env.LOGINS_RELEASE_TOKEN_PATH = join(dir, "token");
  keyBytes = crypto.randomBytes(32);
  writeFileSync(process.env.LOGINS_KEY_PATH, keyBytes);
  writeFileSync(process.env.LOGINS_RELEASE_TOKEN_PATH, TOKEN + "\n");
  vi.resetModules();
  apiMod = await import("@/lib/api");
  listRoute = await import("./route");
  idRoute = await import("./[id]/route");
  releaseRoute = await import("./release/route");
  store = await import("@/lib/logins/store");
});

afterEach(() => {
  vi.restoreAllMocks();
  for (const k of ["LOGINS_DB_PATH", "LOGINS_KEY_PATH", "LOGINS_RELEASE_TOKEN_PATH"]) delete process.env[k];
  rmSync(dir, { recursive: true, force: true });
});

function req(method: string, path: string, user: string | null, body?: unknown): NextRequest {
  const headers = new Headers();
  if (user) headers.set("cookie", `karakos_session=${apiMod.generateSessionToken(user)}`);
  if (body !== undefined) headers.set("content-type", "application/json");
  return new NextRequest(`http://localhost${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

const ctx = (id: string) => ({ params: Promise.resolve({ id }) });
const db = () => store.openStore();

function make(user: string, over: Record<string, unknown> = {}) {
  return listRoute.POST(
    req("POST", "/api/logins", user, {
      owner: user,
      login_url: "https://www.example.com/login",
      username: "household",
      password: FIXTURE,
      ...over,
    })
  );
}

async function created(user: string, over: Record<string, unknown> = {}) {
  const res = await make(user, over);
  expect(res.status).toBe(201);
  return (await res.json()).login as { id: string; site_key: string };
}

function release(over: Record<string, unknown> = {}, headers: Record<string, string> = {}) {
  const h = new Headers({
    host: HOST,
    authorization: `Bearer ${TOKEN}`,
    "content-type": "application/json",
    ...headers,
  });
  return releaseRoute.POST(
    new NextRequest("http://127.0.0.1:3000/api/logins/release", {
      method: "POST",
      headers: h,
      body: JSON.stringify({
        site_key: "example-com",
        origin: "https://www.example.com",
        errand_id: "errand-1",
        errand_title: "Pay the bill",
        requester: "agent",
        for_principal: "alex",
        ...over,
      }),
    })
  );
}

const events = (kind?: string) =>
  db()
    .prepare(`SELECT * FROM login_events ${kind ? "WHERE kind = ?" : ""} ORDER BY rowid`)
    .all(...(kind ? [kind] : [])) as Array<Record<string, unknown>>;

describe("create and list", () => {
  it("seals the password, never stores or returns plaintext, writes a create event", async () => {
    const res = await make("alex", { notes: "second factor is on the fridge", label: "Utility" });
    expect(res.status).toBe(201);
    expect(res.headers.get("cache-control")).toBe("no-store");
    const text = JSON.stringify(await res.json());
    expect(text).not.toContain(FIXTURE);
    expect(text).not.toContain("password_ct");
    expect(text).not.toContain("notes");

    const file = readFileSync(process.env.LOGINS_DB_PATH!);
    expect(file.includes(FIXTURE)).toBe(false);
    expect(file.includes("fridge")).toBe(false);
    expect(statSync(process.env.LOGINS_DB_PATH!).mode & 0o777).toBe(0o600);

    const row = db().prepare("SELECT * FROM logins").get() as Record<string, string | number | null>;
    expect(row.password_ct).toMatch(/^v1:/);
    expect(row.notes_ct).toMatch(/^v1:/);
    expect(row.site_key).toBe("example-com");
    expect(row.origin).toBe("https://www.example.com");
    expect(row.agent_use).toBe(1);
    expect(row.paused).toBe(0);
    expect(row.updated_by).toBe("alex");
    expect(events("create")).toHaveLength(1);
  });

  it("lists only own and shared rows, with the last event and no secrets", async () => {
    await created("alex", { login_url: "https://a.example.org" });
    await created("sam", { login_url: "https://b.example.org" });
    await created("alex", { owner: "shared", login_url: "https://c.example.org" });

    const res = await listRoute.GET(req("GET", "/api/logins", "alex"));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.logins.map((l: { site_key: string }) => l.site_key).sort()).toEqual([
      "a-example-org",
      "c-example-org",
    ]);
    expect(body.logins[0].last_event).toMatchObject({ kind: "create", principal_or_agent: "alex" });
    const text = JSON.stringify(body);
    expect(text).not.toContain(FIXTURE);
    expect(text).not.toContain("_ct");

    const sam = await (await listRoute.GET(req("GET", "/api/logins", "sam"))).json();
    expect(sam.logins.map((l: { site_key: string }) => l.site_key).sort()).toEqual([
      "b-example-org",
      "c-example-org",
    ]);
  });

  it("takes an account name in any case as that account", async () => {
    await created("Alex", { owner: "alex" });
    const list = await (await listRoute.GET(req("GET", "/api/logins", "alex"))).json();
    expect(list.logins).toHaveLength(1);
  });

  it("is a 404 for a configured account that is confined to some pages", async () => {
    process.env.DASHBOARD_PERMISSIONS = JSON.stringify({ sam: { pages: ["/chat"] } });
    expect((await listRoute.GET(req("GET", "/api/logins", "sam"))).status).toBe(404);
    expect((await make("alex", { owner: "sam" })).status).toBe(400);
    delete process.env.DASHBOARD_PERMISSIONS;
  });

  it("returns 409 exists with the id on a duplicate", async () => {
    const first = await created("alex");
    const res = await make("alex");
    expect(res.status).toBe(409);
    expect(await res.json()).toEqual({ error: "exists", id: first.id });
    // Same site and username under another owner is a different row.
    expect((await make("alex", { owner: "shared" })).status).toBe(201);
  });

  it("refuses an owner that is not the caller or shared, and bad input", async () => {
    expect((await make("alex", { owner: "sam" })).status).toBe(400);
    expect((await make("alex", { login_url: "javascript:alert(1)" })).status).toBe(400);
    expect((await make("alex", { password: "" })).status).toBe(400);
    expect((await make("alex", { username: undefined })).status).toBe(400);
    expect(db().prepare("SELECT COUNT(*) n FROM logins").get()).toEqual({ n: 0 });
  });

  it("answers 503 key-unavailable with a wrong-length key, and stores nothing", async () => {
    writeFileSync(process.env.LOGINS_KEY_PATH!, crypto.randomBytes(16));
    const res = await make("alex");
    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ error: "key-unavailable" });
    expect(db().prepare("SELECT COUNT(*) n FROM logins").get()).toEqual({ n: 0 });
    expect(readFileSync(process.env.LOGINS_KEY_PATH!)).toHaveLength(16);
  });

  it("makes the key and the release token on first use, mode 600", async () => {
    rmSync(process.env.LOGINS_KEY_PATH!);
    rmSync(process.env.LOGINS_RELEASE_TOKEN_PATH!);
    await created("alex");
    const key = readFileSync(process.env.LOGINS_KEY_PATH!);
    expect(key).toHaveLength(32);
    expect(statSync(process.env.LOGINS_KEY_PATH!).mode & 0o777).toBe(0o600);
    expect(statSync(process.env.LOGINS_RELEASE_TOKEN_PATH!).mode & 0o777).toBe(0o600);
    expect(readFileSync(process.env.LOGINS_RELEASE_TOKEN_PATH!, "utf8")).toMatch(/^[0-9a-f]{64}\n$/);
    await created("alex", { username: "second" });
    expect(readFileSync(process.env.LOGINS_KEY_PATH!).equals(key)).toBe(true);
  });

  it("never makes a new key for a store that already holds sealed rows", async () => {
    await created("alex");
    rmSync(process.env.LOGINS_KEY_PATH!);
    const res = await make("alex", { username: "second" });
    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ error: "key-unavailable" });
    expect(existsSync(process.env.LOGINS_KEY_PATH!)).toBe(false);
  });

  it("keeps the database, key and token under the workspace by default", async () => {
    delete process.env.LOGINS_DB_PATH;
    delete process.env.LOGINS_KEY_PATH;
    delete process.env.LOGINS_RELEASE_TOKEN_PATH;
    process.env.KARAKOS_HOME = dir;
    try {
      await created("alex");
      expect(existsSync(join(dir, "data", "logins.db"))).toBe(true);
      expect(statSync(join(dir, "config", "secrets", "logins-key")).mode & 0o777).toBe(0o600);
      expect(statSync(join(dir, "config", "secrets", "logins-release-token")).mode & 0o777).toBe(0o600);
    } finally {
      delete process.env.KARAKOS_HOME;
    }
  });
});

describe("who may call", () => {
  it("answers 404 for a user who is not a principal, on every route", async () => {
    const mine = await created("alex");
    const stranger = "guest";
    expect((await listRoute.GET(req("GET", "/api/logins", stranger))).status).toBe(404);
    expect((await make(stranger, { owner: "shared" })).status).toBe(404);
    const patch = await idRoute.PATCH(req("PATCH", `/api/logins/${mine.id}`, stranger, { label: "x" }), ctx(mine.id));
    expect(patch.status).toBe(404);
    const del = await idRoute.DELETE(req("DELETE", `/api/logins/${mine.id}`, stranger), ctx(mine.id));
    expect(del.status).toBe(404);
    expect(db().prepare("SELECT COUNT(*) n FROM logins").get()).toEqual({ n: 1 });
  });

  it("answers 401 with no session", async () => {
    expect((await listRoute.GET(req("GET", "/api/logins", null))).status).toBe(401);
  });

  it("hides another principal's row from patch and delete (404, row untouched)", async () => {
    const sams = await created("sam");
    const patch = await idRoute.PATCH(req("PATCH", `/api/logins/${sams.id}`, "alex", { label: "mine now" }), ctx(sams.id));
    expect(patch.status).toBe(404);
    const del = await idRoute.DELETE(req("DELETE", `/api/logins/${sams.id}`, "alex"), ctx(sams.id));
    expect(del.status).toBe(404);
    expect(db().prepare("SELECT label FROM logins WHERE id = ?").get(sams.id)).toEqual({ label: "example-com" });
  });
});

describe("update and delete", () => {
  it("a new password reseals under the row id and clears a pause", async () => {
    const row = await created("alex");
    db().prepare("UPDATE logins SET paused = 1, paused_reason = 'login failed' WHERE id = ?").run(row.id);
    const before = (db().prepare("SELECT password_ct FROM logins").get() as { password_ct: string }).password_ct;

    const res = await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { password: FIXTURE + "-2" }), ctx(row.id));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(JSON.stringify(body)).not.toContain(FIXTURE);
    expect(body.login).toMatchObject({ paused: false, paused_reason: null });
    const after = db().prepare("SELECT password_ct FROM logins").get() as { password_ct: string };
    expect(after.password_ct).not.toBe(before);
    const { open } = await import("@/lib/logins/seal");
    expect(open(keyBytes, row.id, "password", after.password_ct)).toBe(FIXTURE + "-2");
    const upd = events("update");
    expect(upd).toHaveLength(1);
    expect(upd[0].step).toBe("password");
  });

  it("paused:false clears a pause; paused:true is refused", async () => {
    const row = await created("alex");
    db().prepare("UPDATE logins SET paused = 1, paused_reason = 'why' WHERE id = ?").run(row.id);
    const bad = await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { paused: true }), ctx(row.id));
    expect(bad.status).toBe(400);
    const ok = await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { paused: false }), ctx(row.id));
    expect((await ok.json()).login).toMatchObject({ paused: false });
  });

  it("changes metadata, extra origins and owner; owner change writes owner_change", async () => {
    const row = await created("alex");
    const res = await idRoute.PATCH(
      req("PATCH", `/api/logins/${row.id}`, "alex", {
        label: "Power",
        login_url: "https://billing.example.com/signin",
        agent_use: false,
        owner: "shared",
        extra_origins: ["https://sso.example.net/path"],
      }),
      ctx(row.id)
    );
    expect(res.status).toBe(200);
    const login = (await res.json()).login;
    expect(login).toMatchObject({
      label: "Power",
      origin: "https://billing.example.com",
      agent_use: false,
      owner: "shared",
      extra_origins: ["https://sso.example.net"],
    });
    expect(events("owner_change")[0]).toMatchObject({ step: "alex->shared", principal_or_agent: "alex" });
    // Sam sees it now that it is shared.
    const list = await (await listRoute.GET(req("GET", "/api/logins", "sam"))).json();
    expect(list.logins).toHaveLength(1);
    // A shared row cannot be handed to the other principal.
    const bad = await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { owner: "sam" }), ctx(row.id));
    expect(bad.status).toBe(400);
  });

  it("answers 409 when a change collides, and 400 for no fields", async () => {
    const a = await created("alex", { username: "one" });
    const b = await created("alex", { username: "two" });
    const res = await idRoute.PATCH(req("PATCH", `/api/logins/${b.id}`, "alex", { username: "one" }), ctx(b.id));
    expect(res.status).toBe(409);
    expect(await res.json()).toEqual({ error: "exists", id: a.id });
    const none = await idRoute.PATCH(req("PATCH", `/api/logins/${b.id}`, "alex", {}), ctx(b.id));
    expect(none.status).toBe(400);
  });

  it("delete writes the event, then removes the row", async () => {
    const row = await created("alex");
    const res = await idRoute.DELETE(req("DELETE", `/api/logins/${row.id}`, "alex"), ctx(row.id));
    expect(res.status).toBe(200);
    expect(db().prepare("SELECT COUNT(*) n FROM logins").get()).toEqual({ n: 0 });
    expect(events("delete")).toMatchObject([{ login_id: row.id, principal_or_agent: "alex" }]);
    const again = await idRoute.DELETE(req("DELETE", `/api/logins/${row.id}`, "alex"), ctx(row.id));
    expect(again.status).toBe(404);
  });
});

describe("release", () => {
  it("returns the login and writes the fill event first, with no-store", async () => {
    await created("alex");
    const res = await release();
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(await res.json()).toEqual({ username: "household", password: FIXTURE });
    expect(events("fill")).toMatchObject([
      { state: "released", principal_or_agent: "agent", errand_id: "errand-1", errand_title: "Pay the bill" },
    ]);
  });

  it("accepts an extra origin, and prefers the principal's own row over a shared one", async () => {
    await created("alex", { owner: "shared", username: "shared-user" });
    const own = await created("alex", { username: "own-user" });
    await idRoute.PATCH(req("PATCH", `/api/logins/${own.id}`, "alex", { extra_origins: ["https://sso.example.net"] }), ctx(own.id));
    const res = await release({ origin: "https://sso.example.net" });
    expect(await res.json()).toEqual({ username: "own-user", password: FIXTURE });
    // Sam gets the shared row, not Alex's.
    const l = await release({ for_principal: "sam" });
    expect(await l.json()).toEqual({ username: "shared-user", password: FIXTURE });
  });

  it("no_login when nothing matches, or the row is another principal's", async () => {
    expect(await (await release()).json()).toEqual({ state: "no_login" });
    await created("sam");
    expect(await (await release({ for_principal: "alex" })).json()).toEqual({ state: "no_login" });
  });

  it("refuses a wrong origin with wrong_site and an event", async () => {
    await created("alex");
    for (const origin of ["https://evil.example.com", "http://www.example.com", "not a url"]) {
      const res = await release({ origin });
      expect(await res.json()).toEqual({ state: "wrong_site" });
    }
    expect(events("release_refused")).toHaveLength(3);
    expect(events("fill")).toHaveLength(0);
  });

  it("refuses agent_use=0 and a paused row, with an event each", async () => {
    const row = await created("alex", { agent_use: false });
    expect(await (await release()).json()).toEqual({ state: "not_for_agents" });
    db().prepare("UPDATE logins SET agent_use = 1, paused = 1, paused_reason = 'login failed' WHERE id = ?").run(row.id);
    expect(await (await release()).json()).toEqual({ state: "paused", paused_reason: "login failed" });
    expect(events("release_refused").map((e) => e.state)).toEqual(["not_for_agents", "paused"]);
    expect(events("fill")).toHaveLength(0);
  });

  it("rate limits at 10 fills an hour per site_key, and the 11th is refused", async () => {
    const row = await created("alex");
    for (let i = 0; i < 10; i++) {
      const res = await release();
      expect(await res.json()).toEqual({ username: "household", password: FIXTURE });
      // The browser service's report of each fill is not another release.
      store.addEvent(db(), { login_id: row.id, kind: "fill", principal_or_agent: "agent", state: "signed_in" });
    }
    const over = await release();
    expect(await over.json()).toEqual({ state: "rate_limited" });
    expect(events("fill").filter((e) => e.state === "released")).toHaveLength(10);
    expect(events("release_refused")).toMatchObject([{ state: "rate_limited" }]);
    // Fills older than an hour stop counting.
    db().prepare("UPDATE login_events SET ts = ts - 7200 WHERE kind = 'fill'").run();
    expect(await (await release()).json()).toEqual({ username: "household", password: FIXTURE });
  });

  it("is a bare 404 without the token, with a wrong token, or with the token file missing", async () => {
    await created("alex");
    for (const headers of [{ authorization: "" }, { authorization: "Bearer wrong" }, { authorization: `Bearer ${TOKEN}x` }, { authorization: TOKEN }]) {
      const res = await release({}, headers);
      expect(res.status).toBe(404);
      expect(await res.text()).toBe("");
    }
    rmSync(process.env.LOGINS_RELEASE_TOKEN_PATH!);
    expect((await release()).status).toBe(404);
    writeFileSync(process.env.LOGINS_RELEASE_TOKEN_PATH!, "\n");
    expect((await release({}, { authorization: "Bearer " })).status).toBe(404);
    expect(events("fill")).toHaveLength(0);
  });

  it("releases when Next.js has filled X-Forwarded-For with the loopback address", async () => {
    await created("alex");
    for (const xff of ["127.0.0.1", "::1", "::ffff:127.0.0.1"]) {
      const res = await release({}, { "x-forwarded-for": xff });
      expect(res.status).toBe(200);
      expect((await res.json()).password).toBe(FIXTURE);
    }
  });

  it("is a bare 404 with X-Forwarded-For or the wrong Host", async () => {
    await created("alex");
    for (const headers of <Array<Record<string, string>>>[{ "x-forwarded-for": "203.0.113.9" }, { "x-forwarded-for": "198.51.100.50" }, { "x-forwarded-for": "127.0.0.1, 203.0.113.9" }, { "x-forwarded-for": "127.0.0.1", "x-real-ip": "203.0.113.9" }, { forwarded: "for=203.0.113.9" }, { host: "dashboard.example.com" }, { host: "127.0.0.1:3040" }, { host: "localhost:3000" }]) {
      const res = await release({}, headers);
      expect(res.status).toBe(404);
      expect(await res.text()).toBe("");
    }
    expect(events("fill")).toHaveLength(0);
  });

  it("answers 503 when the key is gone and 500 when the ciphertext will not open, never a password", async () => {
    const row = await created("alex");
    rmSync(process.env.LOGINS_KEY_PATH!);
    const noKey = await release();
    expect(noKey.status).toBe(503);
    expect(await noKey.json()).toEqual({ error: "key-unavailable" });
    writeFileSync(process.env.LOGINS_KEY_PATH!, keyBytes);
    db().prepare("UPDATE logins SET password_ct = 'v1:AAAA' WHERE id = ?").run(row.id);
    const bad = await release();
    expect(bad.status).toBe(500);
    expect(JSON.stringify(await bad.json())).not.toContain(FIXTURE);
    expect(events("fill")).toHaveLength(0);
  });

  it("is 400 for an unknown for_principal or a malformed body", async () => {
    await created("alex");
    expect((await release({ for_principal: "admin" })).status).toBe(400);
    expect((await release({ site_key: 5 })).status).toBe(400);
  });
});

describe("no secret reaches the console", () => {
  it("create, list, patch, release and failures print nothing containing the fixture", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m).mockImplementation(() => {}));
    const row = await created("alex", { notes: FIXTURE });
    await listRoute.GET(req("GET", "/api/logins", "alex"));
    await idRoute.PATCH(req("PATCH", `/api/logins/${row.id}`, "alex", { password: FIXTURE }), ctx(row.id));
    await release();
    await release({ origin: "https://evil.example.com" });
    await make("alex"); // 409
    writeFileSync(process.env.LOGINS_KEY_PATH!, crypto.randomBytes(3));
    await make("alex", { username: "other" }); // 503
    await release({}, { authorization: "Bearer nope" });
    const seen = spies.flatMap((s) => s.mock.calls).map((c) => c.map(String).join(" ")).join("\n");
    expect(seen).not.toContain(FIXTURE);
    expect(seen).not.toContain(TOKEN);
  });
});

describe("middleware", () => {
  it("lets POST /api/logins/release through without a session, and still gates the rest", async () => {
    const { middleware } = await import("@/middleware");
    const post = (path: string, method = "POST") =>
      middleware(new NextRequest(`http://127.0.0.1:3000${path}`, { method }));
    const open = await post("/api/logins/release");
    expect(open.status).toBe(200);
    expect(open.headers.get("x-middleware-next")).toBe("1");
    expect((await post("/api/logins")).status).toBe(401);
    expect((await post("/api/logins/abc", "PATCH")).status).toBe(401);
    expect((await post("/api/logins/release", "GET")).status).toBe(401);
  });
});
