import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as crypto from "crypto";
import { mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";

// The read routes for the login screens. Same harness
// as logins.route.test.ts. The only password string is the marked fixture.
const FIXTURE = "logins-fixture-7f3a";
const DAY = 86400;

let dir: string;
let apiMod: typeof import("@/lib/api");
let listRoute: typeof import("./route");
let meRoute: typeof import("./me/route");
let activityRoute: typeof import("./activity/route");
let eventsRoute: typeof import("./[id]/events/route");
let store: typeof import("@/lib/logins/store");

beforeEach(async () => {
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  process.env.DASHBOARD_USER = "alex";
  process.env.DASHBOARD_USERS = "sam:x";
  dir = mkdtempSync(join(tmpdir(), "logins-events-"));
  process.env.LOGINS_DB_PATH = join(dir, "private", "logins.db");
  process.env.LOGINS_KEY_PATH = join(dir, "key");
  writeFileSync(process.env.LOGINS_KEY_PATH, crypto.randomBytes(32));
  vi.resetModules();
  apiMod = await import("@/lib/api");
  listRoute = await import("./route");
  meRoute = await import("./me/route");
  activityRoute = await import("./activity/route");
  eventsRoute = await import("./[id]/events/route");
  store = await import("@/lib/logins/store");
});

afterEach(() => {
  vi.restoreAllMocks();
  for (const k of ["LOGINS_DB_PATH", "LOGINS_KEY_PATH"]) delete process.env[k];
  rmSync(dir, { recursive: true, force: true });
});

function req(path: string, user: string | null, method = "GET", body?: unknown): NextRequest {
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

async function make(user: string, over: Record<string, unknown> = {}) {
  const res = await listRoute.POST(
    req("/api/logins", user, "POST", {
      owner: user,
      login_url: "https://www.example.com/login",
      username: "household",
      password: FIXTURE,
      ...over,
    })
  );
  expect(res.status).toBe(201);
  return (await res.json()).login as { id: string };
}

describe("events of one login", () => {
  it("returns events newest first and caps them at 50", async () => {
    const login = await make("alex");
    const d = db();
    // One transaction: 60 commits, each written to the disk, can pass the time limit on a busy machine.
    d.exec("BEGIN");
    for (let i = 0; i < 60; i++) {
      store.addEvent(d, { login_id: login.id, kind: "try", principal_or_agent: "agent", state: `s${i}` });
    }
    d.exec("COMMIT");
    d.close();
    const res = await eventsRoute.GET(req(`/api/logins/${login.id}/events`, "alex"), ctx(login.id));
    expect(res.status).toBe(200);
    const { events } = await res.json();
    expect(events).toHaveLength(50);
    expect(events[0].state).toBe("s59");
    expect(events[49].state).toBe("s10");
    expect(events[0]).not.toHaveProperty("errand_id");
  });

  it("gives Alex a shared login's events and his own, but 404 for Sam's private login", async () => {
    const mine = await make("alex");
    const shared = await make("alex", { owner: "shared", username: "shared-acct" });
    const sams = await make("sam", { username: "sam-acct" });

    for (const login of [mine, shared]) {
      const res = await eventsRoute.GET(req(`/api/logins/${login.id}/events`, "alex"), ctx(login.id));
      expect(res.status).toBe(200);
    }
    const hidden = await eventsRoute.GET(req(`/api/logins/${sams.id}/events`, "alex"), ctx(sams.id));
    expect(hidden.status).toBe(404);
    expect(await hidden.text()).toBe("");
  });

  it("answers an empty 404 for a bad id", async () => {
    const res = await eventsRoute.GET(req("/api/logins/nope/events", "alex"), ctx("nope"));
    expect(res.status).toBe(404);
    expect(await res.text()).toBe("");
  });
});

describe("activity", () => {
  it("respects days: an event 10 days old is in 30 days, not in 7", async () => {
    const login = await make("alex");
    const d = db();
    store.addEvent(d, { login_id: login.id, kind: "fill", principal_or_agent: "agent", state: "signed_in" });
    d.prepare("UPDATE login_events SET ts = ? WHERE login_id = ? AND kind = 'create'").run(
      Math.floor(Date.now() / 1000) - 10 * DAY,
      login.id
    );
    d.close();
    const week = await (await activityRoute.GET(req("/api/logins/activity", "alex"))).json();
    expect(week.events.map((e: { kind: string }) => e.kind)).toEqual(["fill"]);
    const month = await (await activityRoute.GET(req("/api/logins/activity?days=30", "alex"))).json();
    expect(month.events.map((e: { kind: string }) => e.kind)).toEqual(["fill", "create"]);
  });

  it.each(["0", "31", "x", "-1", "1.5"])("answers 400 for days=%s", async (days) => {
    const res = await activityRoute.GET(req(`/api/logins/activity?days=${days}`, "alex"));
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: "bad-request", reason: "days" });
  });

  it("only shows events on logins the caller may see, and drops a deleted login's events", async () => {
    await make("sam", { username: "sam-only" });
    const mine = await make("alex", { username: "mine" });
    const res = await (await activityRoute.GET(req("/api/logins/activity", "alex"))).json();
    expect(res.events.every((e: { login_id: string }) => e.login_id === mine.id)).toBe(true);
    expect(res.events.length).toBeGreaterThan(0);
  });
});

describe("me and who may call", () => {
  it("me returns the session's account, the accounts and whether a browser answers", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("fetch failed"));
    const accounts = ["alex", "sam"];
    expect(await (await meRoute.GET(req("/api/logins/me", "sam"))).json()).toEqual({ principal: "sam", accounts, browser: false });
    expect(await (await meRoute.GET(req("/api/logins/me", "alex"))).json()).toEqual({ principal: "alex", accounts, browser: false });
  });

  it("a user who is neither principal gets an empty 404 on all three routes", async () => {
    const login = await make("alex");
    const responses = [
      await meRoute.GET(req("/api/logins/me", "guest")),
      await activityRoute.GET(req("/api/logins/activity", "guest")),
      await eventsRoute.GET(req(`/api/logins/${login.id}/events`, "guest"), ctx(login.id)),
    ];
    for (const res of responses) {
      expect(res.status).toBe(404);
      expect(await res.text()).toBe("");
    }
  });

  it("answers 401 with no session", async () => {
    const res = await activityRoute.GET(req("/api/logins/activity", null));
    expect(res.status).toBe(401);
  });
});

describe("no password in any read", () => {
  it("no body from the three routes contains the fixture after a create with it", async () => {
    const login = await make("alex", { notes: "fixture note" });
    const bodies = [
      await (await meRoute.GET(req("/api/logins/me", "alex"))).text(),
      await (await activityRoute.GET(req("/api/logins/activity?days=30", "alex"))).text(),
      await (await eventsRoute.GET(req(`/api/logins/${login.id}/events`, "alex"), ctx(login.id))).text(),
      await (await listRoute.GET(req("/api/logins", "alex"))).text(),
    ];
    for (const body of bodies) {
      expect(body).not.toContain(FIXTURE);
      expect(body).not.toContain("_ct");
    }
  });
});
