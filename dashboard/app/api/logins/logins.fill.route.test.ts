import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as crypto from "crypto";
import { mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";

// The result route and Try. Every relay call is a
// mocked fetch; nothing here reaches a real browser service. The only password is
// the marked fixture string.
const FIXTURE = "logins-fixture-7f3a";
const TOKEN = "release-token-for-tests";
const HOST = "127.0.0.1:3000";
const ID = "0".repeat(24);

let dir: string;
let apiMod: typeof import("@/lib/api");
let listRoute: typeof import("./route");
let resultRoute: typeof import("./result/route");
let tryRoute: typeof import("./[id]/try/route");
let pollRoute: typeof import("./[id]/try/[run]/route");
let releaseRoute: typeof import("./release/route");
let store: typeof import("@/lib/logins/store");

beforeEach(async () => {
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  process.env.DASHBOARD_USER = "alex";
  process.env.DASHBOARD_USERS = "sam:x";
  dir = mkdtempSync(join(tmpdir(), "logins-fill-"));
  process.env.LOGINS_DB_PATH = join(dir, "private", "logins.db");
  process.env.LOGINS_KEY_PATH = join(dir, "key");
  process.env.LOGINS_RELEASE_TOKEN_PATH = join(dir, "token");
  delete process.env.LOGINS_BROWSER_URL;
  writeFileSync(process.env.LOGINS_KEY_PATH, crypto.randomBytes(32));
  writeFileSync(process.env.LOGINS_RELEASE_TOKEN_PATH, TOKEN + "\n");
  vi.resetModules();
  apiMod = await import("@/lib/api");
  listRoute = await import("./route");
  resultRoute = await import("./result/route");
  tryRoute = await import("./[id]/try/route");
  pollRoute = await import("./[id]/try/[run]/route");
  releaseRoute = await import("./release/route");
  store = await import("@/lib/logins/store");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  for (const k of ["LOGINS_DB_PATH", "LOGINS_KEY_PATH", "LOGINS_RELEASE_TOKEN_PATH", "LOGINS_BROWSER_URL"]) delete process.env[k];
  rmSync(dir, { recursive: true, force: true });
});

function req(method: string, path: string, user: string | null, body?: unknown, extra: Record<string, string> = {}): NextRequest {
  const headers = new Headers(extra);
  if (user) headers.set("cookie", `karakos_session=${apiMod.generateSessionToken(user)}`);
  if (body !== undefined) headers.set("content-type", "application/json");
  return new NextRequest(`http://localhost${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

const ctx = (id: string) => ({ params: Promise.resolve({ id }) });
const runCtx = (id: string, run: string) => ({ params: Promise.resolve({ id, run }) });
const db = () => store.openStore();

async function created(user: string, over: Record<string, unknown> = {}) {
  const res = await listRoute.POST(
    req("POST", "/api/logins", user, {
      owner: user,
      login_url: "https://www.example.com/login",
      username: "household",
      password: FIXTURE,
      ...over,
    })
  );
  expect(res.status).toBe(201);
  return (await res.json()).login as { id: string; site_key: string };
}

function result(over: Record<string, unknown> = {}, headers: Record<string, string> = {}) {
  const h = new Headers({
    host: HOST,
    authorization: `Bearer ${TOKEN}`,
    "content-type": "application/json",
    ...headers,
  });
  return resultRoute.POST(
    new NextRequest("http://127.0.0.1:3000/api/logins/result", {
      method: "POST",
      headers: h,
      body: JSON.stringify({
        site_key: "example-com",
        for_principal: "alex",
        errand_id: "errand-1",
        state: "signed_in",
        step: "submitted",
        site_message: "",
        ...over,
      }),
    })
  );
}

const events = (kind?: string) =>
  db()
    .prepare(`SELECT * FROM login_events ${kind ? "WHERE kind = ?" : ""} ORDER BY rowid`)
    .all(...(kind ? [kind] : [])) as Array<Record<string, unknown>>;
const rowOf = (id: string) => db().prepare("SELECT paused, paused_reason FROM logins WHERE id = ?").get(id) as { paused: number; paused_reason: string | null };

describe("POST /api/logins/result", () => {
  it("is a bare 404 without the token, with a wrong token, a missing token file, X-Forwarded-For or the wrong Host", async () => {
    await created("alex");
    const refusals: Array<Record<string, string>> = [
      { authorization: "" },
      { authorization: "Bearer nope" },
      { "x-forwarded-for": "203.0.113.9" },
      { host: "dashboard.example.com" },
    ];
    for (const h of refusals) {
      const res = await result({}, h);
      expect(res.status).toBe(404);
      expect(await res.text()).toBe("");
    }
    rmSync(process.env.LOGINS_RELEASE_TOKEN_PATH!);
    expect((await result()).status).toBe(404);
    expect(events("fill")).toHaveLength(0);
  });

  it("is 400 for a state outside the relay's thirteen, and for a malformed body", async () => {
    const row = await created("alex");
    for (const state of ["released", "success", "", 5, null]) {
      expect((await result({ state })).status).toBe(400);
    }
    expect((await result({ for_principal: "guest" })).status).toBe(400);
    expect((await result({ site_key: undefined })).status).toBe(400);
    expect(events("fill")).toHaveLength(0);
    expect(rowOf(row.id).paused).toBe(0);
  });

  it("accepts every one of the thirteen relay states", async () => {
    await created("alex");
    const states = "signed_in rejected locked needs_code timeout form_not_found unconfirmed no_login wrong_site paused not_for_agents browser_busy rate_limited".split(" ");
    expect(states).toHaveLength(13);
    for (const state of states) expect((await result({ state })).status).toBe(200);
    expect(events("fill").map((e) => e.state)).toEqual(states);
  });

  it("pauses on rejected, locked and form_not_found with the state as the reason", async () => {
    for (const state of ["rejected", "locked", "form_not_found"]) {
      const row = await created("alex", { login_url: `https://${state.replace(/_/g, "")}.example.org/login` });
      const res = await result({ site_key: row.site_key, state, step: "waiting" });
      expect(res.status).toBe(200);
      expect(await res.json()).toEqual({ login_id: row.id });
      expect(rowOf(row.id)).toEqual({ paused: 1, paused_reason: state });
    }
  });

  it("does not pause on signed_in, and does not clear an earlier pause", async () => {
    const row = await created("alex");
    expect((await result({ state: "signed_in" })).status).toBe(200);
    expect(rowOf(row.id)).toEqual({ paused: 0, paused_reason: null });
    await result({ state: "rejected" });
    await result({ state: "signed_in" });
    expect(rowOf(row.id)).toEqual({ paused: 1, paused_reason: "rejected" });
    for (const state of ["timeout", "needs_code", "browser_busy"]) {
      const other = await created("alex", { login_url: `https://${state.replace(/_/g, "")}.example.net` });
      await result({ site_key: other.site_key, state });
      expect(rowOf(other.id).paused).toBe(0);
    }
  });

  it("writes a fill event with the state and step, titled from the release for the same errand", async () => {
    const row = await created("alex");
    const rel = await releaseRoute.POST(
      new NextRequest("http://127.0.0.1:3000/api/logins/release", {
        method: "POST",
        headers: new Headers({ host: HOST, authorization: `Bearer ${TOKEN}`, "content-type": "application/json" }),
        body: JSON.stringify({
          site_key: "example-com",
          origin: "https://www.example.com",
          errand_id: "errand-9",
          errand_title: "Pay the bill",
          requester: "agent",
          for_principal: "alex",
        }),
      })
    );
    expect(rel.status).toBe(200);
    await result({ errand_id: "errand-9", state: "signed_in", step: "submitted" });
    await result({ errand_id: "never-released", state: "timeout", step: "" });
    const fills = events("fill");
    expect(fills[1]).toMatchObject({ login_id: row.id, errand_id: "errand-9", errand_title: "Pay the bill", state: "signed_in", step: "submitted", principal_or_agent: "agent" });
    expect(fills[2]).toMatchObject({ errand_title: "", state: "timeout" });
  });

  it("replies {login_id: null} and writes nothing when no row matches, and prefers the principal's own row", async () => {
    const none = await result({ site_key: "nowhere-example" });
    expect(await none.json()).toEqual({ login_id: null });
    const sams = await created("sam");
    expect(await (await result({ for_principal: "alex" })).json()).toEqual({ login_id: null });
    const shared = await created("alex", { owner: "shared", username: "shared-user" });
    const own = await created("alex", { username: "own-user" });
    expect(sams.id).not.toBe(own.id);
    expect(await (await result({ for_principal: "alex" })).json()).toEqual({ login_id: own.id });
    expect(shared.id).not.toBe(own.id);
  });
});

// ---- Try ----------------------------------------------------------------------

interface Relay {
  calls: Array<{ url: string; init?: RequestInit }>;
  resolveFill: (body: unknown, ok?: boolean) => void;
  rejectFill: () => void;
  progress: { step: string | null };
}

function stubRelay(): Relay {
  const relay: Relay = { calls: [], resolveFill: () => {}, rejectFill: () => {}, progress: { step: "opened the page" } };
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      // The availability probe is not part of a run.
      if (String(url).endsWith("errand_id=availability-probe")) {
        return Promise.resolve(new Response(JSON.stringify({ errand_id: "availability-probe", step: null }), { status: 200 }));
      }
      relay.calls.push({ url: String(url), init });
      if (String(url).includes("/relay/fill/progress")) {
        return Promise.resolve(new Response(JSON.stringify({ step: relay.progress.step }), { status: 200 }));
      }
      return new Promise<Response>((resolve, reject) => {
        relay.resolveFill = (body, ok = true) => resolve(new Response(JSON.stringify(body), { status: ok ? 200 : 502 }));
        relay.rejectFill = () => reject(new TypeError("fetch failed"));
      });
    })
  );
  return relay;
}

const tick = () => new Promise((r) => setTimeout(r, 0));

describe("POST /api/logins/<id>/try", () => {
  it("is 401 with no session, and 404 for a stranger, a bad id, an unknown id and another principal's row", async () => {
    const mine = await created("alex");
    const relay = stubRelay();
    expect((await tryRoute.POST(req("POST", `/api/logins/${mine.id}/try`, null, {}), ctx(mine.id))).status).toBe(401);
    expect((await tryRoute.POST(req("POST", `/api/logins/${mine.id}/try`, "guest", {}), ctx(mine.id))).status).toBe(404);
    expect((await tryRoute.POST(req("POST", `/api/logins/${mine.id}/try`, "sam", {}), ctx(mine.id))).status).toBe(404);
    expect((await tryRoute.POST(req("POST", "/api/logins/zz/try", "alex", {}), ctx("zz"))).status).toBe(404);
    expect((await tryRoute.POST(req("POST", `/api/logins/${ID}/try`, "alex", {}), ctx(ID))).status).toBe(404);
    expect(relay.calls).toHaveLength(0);
  });

  it("is browser_unavailable, and changes nothing, while no browser service answers", async () => {
    const row = await created("alex");
    db().prepare("UPDATE logins SET paused = 1, paused_reason = 'rejected' WHERE id = ?").run(row.id);
    for (const answer of [
      () => Promise.reject(new TypeError("fetch failed")),
      () => Promise.resolve(new Response("{}", { status: 404 })),
      () => Promise.resolve(new Response(JSON.stringify({ step: null }), { status: 200 })),
    ]) {
      vi.stubGlobal("fetch", vi.fn(answer));
      const res = await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", {}), ctx(row.id));
      expect(res.status).toBe(503);
      expect(await res.json()).toEqual({ error: "browser_unavailable" });
    }
    expect(rowOf(row.id)).toEqual({ paused: 1, paused_reason: "rejected" });
    expect((await tryRoute.POST(req("POST", `/api/logins/${ID}/try`, "alex", {}), ctx(ID))).status).toBe(404);
  });

  it("clears the pause, calls the relay without awaiting it, and replies 202 with a 16-hex run", async () => {
    const row = await created("alex");
    db().prepare("UPDATE logins SET paused = 1, paused_reason = 'rejected' WHERE id = ?").run(row.id);
    const relay = stubRelay(); // the relay call never resolves in this test
    const res = await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", {}), ctx(row.id));
    expect(res.status).toBe(202);
    expect(res.headers.get("cache-control")).toBe("no-store");
    const { run } = await res.json();
    expect(run).toMatch(/^[0-9a-f]{16}$/);
    expect(rowOf(row.id)).toEqual({ paused: 0, paused_reason: null });
    await tick();
    expect(relay.calls).toHaveLength(1);
    expect(relay.calls[0].url).toBe("http://127.0.0.1:3030/relay/fill");
    expect(relay.calls[0].init?.method).toBe("POST");
    expect(JSON.parse(String(relay.calls[0].init?.body))).toEqual({
      site_key: "example-com",
      errand_id: `try-${run}`,
      errand_title: "Try the saved login",
      requester: "alex",
      for_principal: "alex",
      open_url: "https://www.example.com/login",
    });
    expect(String(relay.calls[0].init?.body)).not.toContain(FIXTURE);
  });

  it("uses LOGINS_BROWSER_URL when set", async () => {
    process.env.LOGINS_BROWSER_URL = "http://relay.invalid:9999/";
    const row = await created("alex");
    const relay = stubRelay();
    await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", {}), ctx(row.id));
    await tick();
    expect(relay.calls[0].url).toBe("http://relay.invalid:9999/relay/fill");
  });

  it("polls: pending with the relay's step, then the outcome once the relay answers", async () => {
    const row = await created("alex");
    const relay = stubRelay();
    const { run } = await (await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", {}), ctx(row.id))).json();
    await tick();

    const pending = await (await pollRoute.GET(req("GET", `/api/logins/${row.id}/try/${run}`, "alex"), runCtx(row.id, run))).json();
    expect(pending).toEqual({ state: null, step: "opened the page", site_message: "", done: false });
    expect(relay.calls.some((c) => c.url === `http://127.0.0.1:3030/relay/fill/progress?errand_id=try-${run}`)).toBe(true);

    relay.resolveFill({ state: "rejected", step: "submitted", site_message: "Wrong password" });
    await tick();
    const done = await (await pollRoute.GET(req("GET", `/api/logins/${row.id}/try/${run}`, "alex"), runCtx(row.id, run))).json();
    expect(done).toEqual({ state: "rejected", step: "submitted", site_message: "Wrong password", done: true });
    const progressCalls = relay.calls.filter((c) => c.url.includes("progress")).length;
    await pollRoute.GET(req("GET", `/api/logins/${row.id}/try/${run}`, "alex"), runCtx(row.id, run));
    expect(relay.calls.filter((c) => c.url.includes("progress")).length).toBe(progressCalls); // done runs are not re-asked
  });

  it("ends the run as timeout when the relay cannot be reached, answers badly or says something unknown", async () => {
    const row = await created("alex");
    const relay = stubRelay();
    const start = async () => (await (await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", {}), ctx(row.id))).json()).run as string;
    const poll = async (run: string) => (await pollRoute.GET(req("GET", `/api/logins/${row.id}/try/${run}`, "alex"), runCtx(row.id, run))).json();
    const expected = { state: "timeout", site_message: "The browser did not answer.", done: true };

    const a = await start();
    await tick();
    relay.rejectFill();
    await tick();
    expect(await poll(a)).toMatchObject(expected);

    const b = await start();
    await tick();
    relay.resolveFill({}, false);
    await tick();
    expect(await poll(b)).toMatchObject(expected);

    const c = await start();
    await tick();
    relay.resolveFill({ state: "made-up" });
    await tick();
    expect(await poll(c)).toMatchObject(expected);
  });

  it("404s an unknown run, a run of another login, another principal's poll and an expired run", async () => {
    const row = await created("alex");
    const shared = await created("alex", { owner: "shared", username: "s" });
    stubRelay();
    const { run } = await (await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", {}), ctx(row.id))).json();
    const poll = (id: string, r: string, user: string) => pollRoute.GET(req("GET", `/api/logins/${id}/try/${r}`, user), runCtx(id, r));
    expect((await poll(row.id, "f".repeat(16), "alex")).status).toBe(404);
    expect((await poll(row.id, "nothex", "alex")).status).toBe(404);
    expect((await poll(shared.id, run, "alex")).status).toBe(404);
    expect((await poll(row.id, run, "sam")).status).toBe(404);
    expect((await poll(row.id, run, "alex")).status).toBe(200);
    const realNow = Date.now();
    vi.spyOn(Date, "now").mockReturnValue(realNow + 11 * 60 * 1000);
    expect((await poll(row.id, run, "alex")).status).toBe(404);
  });
});

describe("no secret reaches the console", () => {
  it("result, try and a poll print nothing containing the fixture or the token", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m).mockImplementation(() => {}));
    const row = await created("alex", { notes: FIXTURE });
    const relay = stubRelay();
    await result({ state: "rejected", site_message: FIXTURE });
    await result({}, { authorization: "Bearer nope" });
    const { run } = await (await tryRoute.POST(req("POST", `/api/logins/${row.id}/try`, "alex", {}), ctx(row.id))).json();
    relay.rejectFill();
    await tick();
    await pollRoute.GET(req("GET", `/api/logins/${row.id}/try/${run}`, "alex"), runCtx(row.id, run));
    const seen = spies.flatMap((s) => s.mock.calls).map((c) => c.map(String).join(" ")).join("\n");
    expect(seen).not.toContain(FIXTURE);
    expect(seen).not.toContain(TOKEN);
  });
});

describe("middleware", () => {
  it("lets POST /api/logins/result through without a session, and nothing else new", async () => {
    const { middleware } = await import("@/middleware");
    const call = (path: string, method = "POST") => middleware(new NextRequest(`http://127.0.0.1:3000${path}`, { method }));
    const open = await call("/api/logins/result");
    expect(open.status).toBe(200);
    expect(open.headers.get("x-middleware-next")).toBe("1");
    expect((await call("/api/logins/result", "GET")).status).toBe(401);
    expect((await call(`/api/logins/${ID}/try`)).status).toBe(401);
    expect((await call(`/api/logins/${ID}/show`)).status).toBe(401);
  });
});
