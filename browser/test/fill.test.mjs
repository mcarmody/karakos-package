// /relay/fill against a locally launched Chromium, a local fixture site and a fake hub. Fixture strings only.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { startFakeHub } from "./fake-hub.mjs";
import { releaseCall } from "../fill.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = path.join(HERE, "..", "server.mjs");
const FIX = path.join(HERE, "fixtures");
const require = createRequire(import.meta.url);
const PW_CORE = process.env.PLAYWRIGHT_CORE || "playwright-core";
const { chromium } = require(PW_CORE);
// The Chromium `npx playwright-core install chromium` puts down; CHROME_PATH points somewhere else.
const CHROME = process.env.CHROME_PATH || chromium.executablePath();

const PASS = "fixture-marker-7f3a";
const WRONG = "fixture-marker-7f3a-wrong";
const TOKEN = "fixture-marker-7f3a-token";
const USER = "fixture-marker-7f3a@example.invalid";
const SITE_KEY = "127-0-0-1"; // siteKeyFrom of the loopback fixture origin
const ANSWER_KEYS = ["errand_id", "login_id", "site_message", "state", "step"];

const fixture = (n) => fs.readFileSync(path.join(FIX, n), "utf8");
const freePort = () =>
  new Promise((resolve) => {
    const s = net.createServer();
    s.listen(0, "127.0.0.1", () => {
      const p = s.address().port;
      s.close(() => resolve(p));
    });
  });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const form = (req) =>
  new Promise((r) => {
    let b = "";
    req.on("data", (c) => (b += c));
    req.on("end", () => r(Object.fromEntries(new URLSearchParams(b))));
  });
const page200 = (res, body) => {
  res.writeHead(200, { "Content-Type": "text/html" });
  res.end(body);
};
const redirect = (res, to) => {
  res.writeHead(303, { Location: to });
  res.end();
};
const errorPage = (msg, pw) => fixture("fill-error.html").replace("{{MSG}}", esc(msg)).replace("{{PW}}", esc(pw));

// --- fixture site (the sign-in pages) ---------------------------------------
const fx = { hits: {} };
let fxServer;
let fxBase;
const PAGES = {
  "/fill/login": "fill-login.html",
  "/fill/step1": "fill-step1.html",
  "/fill/menu": "fill-menu-first.html",
  "/fill/step2": "fill-step2.html",
  "/fill/code": "fill-code.html",
  "/fill/vanish": "fill-vanish.html",
  "/fill/blank": "fill-blank.html",
  "/fill/shadow": "fill-shadow.html",
  "/fill/home": "fill-home.html",
  "/fill/pk": "passkey-choice.html",
  "/fill/pk2": "passkey-choice2.html",
  "/fill/pkonly": "passkey-only-login.html",
  "/fill/pkdone": "passkey-only.html",
};
async function fxHandler(req, res) {
  const p = new URL(req.url, "http://x").pathname;
  fx.hits[p] = (fx.hits[p] || 0) + 1;
  if (req.method === "GET" && PAGES[p]) return page200(res, fixture(PAGES[p]));
  if (req.method === "POST" && p === "/fill/auth") {
    const f = await form(req);
    const email = f.email || "";
    if (email.startsWith("slow")) return void setTimeout(() => redirect(res, "/fill/home"), 6000);
    if (email.startsWith("locked")) return page200(res, errorPage("Too many attempts. Try again later.", f.password || ""));
    if (email.startsWith("code")) return redirect(res, "/fill/code");
    if (email.startsWith("vanish")) return redirect(res, "/fill/vanish");
    if (f.password === PASS && email === USER) return redirect(res, "/fill/home");
    return page200(res, errorPage("Incorrect email or password", f.password || ""));
  }
  if (req.method === "POST" && p === "/fill/step1") {
    await form(req);
    return redirect(res, "/fill/step2");
  }
  if (req.method === "POST" && p === "/fill/pk1") {
    await form(req);
    return redirect(res, "/fill/pk2");
  }
  if (req.method === "POST" && p === "/fill/pkauth") {
    await form(req);
    return redirect(res, "/fill/pkdone");
  }
  if (req.method === "POST" && p === "/fill/step2") {
    const f = await form(req);
    return redirect(res, f.password === PASS ? "/fill/home" : "/fill/step2?bad=1");
  }
  res.writeHead(404);
  res.end("nope");
}

// --- harness ------------------------------------------------------------------
let chrome;
let cdp;
let ctx;
let cdpPort;
let hub;
let tokenDir;
let tokenPath;
const allOut = []; // every relay's captured stdout and stderr, for the leak check

before(async () => {
  fxServer = http.createServer((q, s) => fxHandler(q, s).catch(() => s.end()));
  await new Promise((r) => fxServer.listen(0, "127.0.0.1", r));
  fxBase = `http://127.0.0.1:${fxServer.address().port}`;
  hub = await startFakeHub({ token: TOKEN });
  tokenDir = fs.mkdtempSync(path.join(os.tmpdir(), "fill-test-"));
  tokenPath = path.join(tokenDir, "logins-release-token");
  fs.writeFileSync(tokenPath, TOKEN + "\n");
  cdpPort = await freePort();
  chrome = await chromium.launch({ headless: true, executablePath: CHROME, args: [`--remote-debugging-port=${cdpPort}`] });
  cdp = await chromium.connectOverCDP(`http://127.0.0.1:${cdpPort}`);
  ctx = cdp.contexts()[0];
});

after(async () => {
  await cdp?.close().catch(() => {});
  await chrome?.close();
  fxServer?.closeAllConnections();
  await new Promise((r) => fxServer.close(r));
  await hub?.close();
  fs.rmSync(tokenDir, { recursive: true, force: true });
});

async function start(extraEnv = {}) {
  const port = await freePort();
  const out = { stdout: "", stderr: "" };
  allOut.push(out);
  const env = {
    ...process.env,
    PORT: String(port),
    HOST: "127.0.0.1",
    CDP_URL: `http://127.0.0.1:${cdpPort}`,
    PLAYWRIGHT_CORE: PW_CORE,
    STEP_TIMEOUT_MS: "4000",
    LOGINS_RELEASE_URL: hub.url,
    LOGINS_RELEASE_TOKEN_PATH: tokenPath,
    FILL_TIMEOUT_MS: "3000",
    BROWSER_SIGNIN_CONFIG: path.join(tokenDir, "browser-signin.json"),
    ...extraEnv,
  };
  delete env.RELEASE_HOST_HEADER;
  delete env.DASHBOARD_PORT;
  delete env.LOGINS_BROWSER_URL;
  if (!("FILL_ADAPTERS" in extraEnv)) delete env.FILL_ADAPTERS;
  if (!("PASSKEY_SKIP_SITES" in extraEnv)) delete env.PASSKEY_SKIP_SITES;
  if (!("DEBUG" in extraEnv)) delete env.DEBUG;
  const child = spawn(process.execPath, [SERVER], { env });
  child.stdout.on("data", (d) => (out.stdout += d));
  child.stderr.on("data", (d) => (out.stderr += d));
  const base = `http://127.0.0.1:${port}`;
  for (let i = 0; i < 100; i++) {
    try {
      if ((await fetch(`${base}/relay/fill/progress`)).ok) break;
    } catch {}
    await sleep(50);
  }
  const stop = () =>
    new Promise((r) => {
      if (child.exitCode !== null) return r();
      child.once("exit", r);
      child.kill();
    });
  return { base, port, out, child, stop };
}

const body = (over = {}) => ({
  site_key: SITE_KEY,
  errand_id: "errand-1",
  errand_title: "Test errand",
  requester: "main",
  for_principal: "sam",
  ...over,
});

// POST /relay/fill. `headers` may carry Host and forwarding headers (node:http, not fetch, so Host is honoured).
function rawReq(s, method, route, { json, headers = {} } = {}) {
  return new Promise((resolve, reject) => {
    const data = json === undefined ? null : Buffer.from(JSON.stringify(json));
    const req = http.request(
      {
        method,
        hostname: "127.0.0.1",
        port: s.port,
        path: route,
        headers: { ...(data ? { "Content-Type": "application/json", "Content-Length": data.length } : {}), ...headers },
      },
      (res) => {
        let text = "";
        res.on("data", (c) => (text += c));
        res.on("end", () => {
          let j = null;
          try {
            j = JSON.parse(text);
          } catch {}
          resolve({ status: res.statusCode, text, json: j });
        });
      },
    );
    req.on("error", reject);
    req.end(data ?? undefined);
  });
}
const doFill = (s, over, headers) => rawReq(s, "POST", "/relay/fill", { json: body(over), headers });
const progress = (s, id = "errand-1", headers) =>
  rawReq(s, "GET", `/relay/fill/progress?errand_id=${encodeURIComponent(id)}`, { headers });

// Read a field through a raw CDP Runtime.evaluate: Playwright's own reads wait out a pending navigation.
async function pwValue(page) {
  const cdpSession = await ctx.newCDPSession(page);
  try {
    const r = await cdpSession.send("Runtime.evaluate", {
      expression: 'JSON.stringify(Array.prototype.map.call(document.querySelectorAll("input[type=password]"), function (e) { return e.value; }))',
      returnByValue: true,
    });
    return JSON.parse(r.result.value);
  } finally {
    await cdpSession.detach().catch(() => {});
  }
}

async function openPage(url) {
  const page = await ctx.newPage();
  await page.goto(url, { waitUntil: "load" });
  return page;
}

// One case: fresh hub, a relay, the fixture tab; everything closed afterwards.
async function scenario({ relayEnv, login, tab = "/fill/login" } = {}, fn) {
  hub.reset();
  fx.hits = {};
  if (login) hub.setLogin(login.siteKey ?? SITE_KEY, "sam", { origin: fxBase, username: USER, password: PASS, ...login.row });
  const s = await start(relayEnv);
  const pages = [];
  try {
    const page = tab ? await openPage(`${fxBase}${tab}`) : null;
    if (page) pages.push(page);
    await fn({ s, page });
  } finally {
    await s.stop();
    for (const p of ctx.pages()) if (/^https?:/.test(p.url())) await p.close().catch(() => {});
  }
}

const noSecrets = (text) => {
  assert.ok(!text.includes(PASS), "fixture password in text");
  assert.ok(!text.includes(USER), "fixture username in text");
};

// --- cases ----------------------------------------------------------------

test("1. signed_in on the single page", () =>
  scenario({ login: {} }, async ({ s, page }) => {
    const r = await doFill(s);
    assert.equal(r.status, 200);
    assert.deepEqual(Object.keys(r.json).sort(), ANSWER_KEYS);
    assert.equal(r.json.state, "signed_in");
    assert.equal(r.json.step, "confirmed");
    assert.equal(r.json.errand_id, "errand-1");
    assert.equal(r.json.login_id, null);
    noSecrets(r.text);
    assert.ok(page.url().endsWith("/fill/home"));
    const rel = hub.requests.filter((q) => q.route === "/api/logins/release");
    assert.equal(rel.length, 1);
    assert.deepEqual(Object.keys(rel[0].body).sort(), ["errand_id", "errand_title", "for_principal", "origin", "requester", "site_key"]);
    assert.equal(rel[0].body.origin, fxBase);
  }));

test("1b. a menu button before a type=button Sign in is not pressed", () =>
  scenario({ login: {}, tab: "/fill/menu" }, async ({ s, page }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "signed_in");
    assert.ok(page.url().endsWith("/fill/home"));
    noSecrets(r.text);
  }));

test("2. two-step form", () =>
  scenario({ login: {}, tab: "/fill/step1" }, async ({ s, page }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "signed_in");
    assert.equal(r.json.step, "confirmed");
    assert.ok(page.url().endsWith("/fill/home"));
    assert.equal(fx.hits["/fill/step1"], 2); // one GET, one POST
    assert.equal(fx.hits["/fill/step2"], 2);
    noSecrets(r.text);
  }));

test("2b. passkey prompt skipped, Use my password clicked, signed_in", () =>
  scenario({ login: { siteKey: "login-microsoftonline-com" }, tab: "/fill/pk" }, async ({ s, page }) => {
    const r = await doFill(s, { site_key: "login-microsoftonline-com" });
    assert.equal(r.json.state, "signed_in");
    assert.equal(r.json.step, "confirmed");
    assert.ok(page.url().endsWith("/fill/home"));
    noSecrets(r.text);
  }));

test("2c. passkey text with no password box is unconfirmed", () =>
  scenario({ login: { siteKey: "login-microsoftonline-com" }, tab: "/fill/pkonly" }, async ({ s }) => {
    const r = await doFill(s, { site_key: "login-microsoftonline-com" });
    assert.equal(r.json.state, "unconfirmed");
    assert.equal(r.json.site_message, "The site asked for a passkey.");
    noSecrets(r.text);
  }));

test("3. rejected, password field cleared", () =>
  scenario({ login: { row: { password: WRONG } } }, async ({ s, page }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "rejected");
    assert.equal(r.json.site_message, "Incorrect email or password");
    assert.equal(r.json.step, "submitted");
    assert.ok(!r.text.includes(WRONG));
    assert.equal(await page.locator("input[type=password]").inputValue(), "");
  }));

test("4. locked", () =>
  scenario({ login: { row: { username: "locked-fixture-marker-7f3a@example.invalid" } } }, async ({ s, page }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "locked");
    assert.equal(await page.locator("input[type=password]").inputValue(), "");
  }));

test("5. needs_code", () =>
  scenario({ login: { row: { username: "code-fixture-marker-7f3a@example.invalid" } } }, async ({ s, page }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "needs_code");
    assert.ok(page.url().endsWith("/fill/code"));
  }));

test("6. timeout, password field cleared", () =>
  scenario(
    { relayEnv: { FILL_TIMEOUT_MS: "1500" }, login: { row: { username: "slow-fixture-marker-7f3a@example.invalid" } } },
    async ({ s, page }) => {
      const r = await doFill(s);
      assert.equal(r.json.state, "timeout");
      assert.deepEqual(await pwValue(page), [""]);
    },
  ));

test("7. unconfirmed when the password field just vanishes", () =>
  scenario({ login: { row: { username: "vanish-fixture-marker-7f3a@example.invalid" } }, tab: "/fill/vanish" }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "unconfirmed");
    assert.equal(r.json.step, "submitted");
  }));

test("8. form_not_found on a blank page: no hub call", () =>
  scenario({ login: {}, tab: "/fill/blank" }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.status, 200);
    assert.equal(r.json.state, "form_not_found");
    assert.equal(r.json.step, null);
    assert.equal(hub.hits.release, 0);
  }));

test("8a. sign-in fields inside a closed shadow root are found and filled", () =>
  scenario({ login: {}, tab: "/fill/shadow" }, async ({ s, page }) => {
    assert.equal(await page.locator("input").count(), 0); // the fixture hides them from every light-DOM query
    const r = await doFill(s);
    assert.equal(r.json.state, "signed_in");
    assert.equal(r.json.step, "confirmed");
    assert.ok(page.url().endsWith("/fill/home"));
    noSecrets(r.text);
  }));

test("8a2. closed shadow root, wrong password: rejected, not signed_in", () =>
  scenario({ login: { row: { password: WRONG } }, tab: "/fill/shadow" }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "rejected");
    assert.ok(!r.text.includes(WRONG));
  }));

test("8b. no open page: form_not_found, no hub call", () =>
  scenario({ login: {}, tab: null }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "form_not_found");
    assert.equal(r.json.site_message, "Open the sign-in page first.");
    assert.equal(hub.hits.release, 0);
  }));

test("8c. a Try's open_url opens the sign-in page itself when no tab is open", () =>
  scenario({ login: {}, tab: null }, async ({ s }) => {
    const r = await doFill(s, { open_url: `${fxBase}/fill/login` });
    assert.equal(r.status, 200);
    assert.equal(r.json.state, "signed_in");
    assert.equal(r.json.step, "confirmed");
    noSecrets(r.text);
  }));

test("8d. a Try's open_url uses a new tab and leaves the open tab alone", () =>
  scenario({ login: {}, tab: "/fill/blank" }, async ({ s, page }) => {
    const r = await doFill(s, { open_url: `${fxBase}/fill/login` });
    assert.equal(r.json.state, "signed_in");
    assert.ok(page.url().endsWith("/fill/blank"));
  }));

test("9. wrong_site: nothing typed", () =>
  scenario({ login: { row: { origin: "http://other.example.invalid" } } }, async ({ s, page }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "wrong_site");
    assert.equal(fx.hits["/fill/auth"] || 0, 0);
    assert.equal(await page.locator("input[type=email]").inputValue(), "");
    assert.equal(await page.locator("input[type=password]").inputValue(), "");
  }));

test("10. pass-through states type nothing", async () => {
  const cases = [
    ["no_login", null],
    ["not_for_agents", { agent_use: false }],
    ["paused", { paused: "rejected by the site" }],
    ["rate_limited", {}],
  ];
  for (const [state, row] of cases) {
    await scenario({ login: row === null ? undefined : { row } }, async ({ s, page }) => {
      if (state === "rate_limited") {
        for (let i = 0; i < 10; i++) {
          const rc = await releaseCall({
            url: hub.url,
            tokenPath,
            hostHeader: "127.0.0.1:3000",
            body: body({ origin: fxBase }),
          });
          assert.equal(rc.kind, "creds");
        }
      }
      const r = await doFill(s);
      assert.equal(r.json.state, state, state);
      assert.equal(fx.hits["/fill/auth"] || 0, 0);
      assert.equal(await page.locator("input[type=email]").inputValue(), "");
      noSecrets(r.text);
      if (state === "paused") assert.ok(r.json.site_message.includes("paused"));
    });
  }
});

test("11. browser_busy while a fill runs", () =>
  scenario({ login: { row: { username: "slow-fixture-marker-7f3a@example.invalid" } } }, async ({ s }) => {
    const first = doFill(s);
    for (let i = 0; i < 100 && (await progress(s)).json.step !== "submitted"; i++) await sleep(50);
    const second = await doFill(s, { errand_id: "errand-2" });
    assert.equal(second.status, 200);
    assert.equal(second.json.state, "browser_busy");
    assert.equal(second.json.errand_id, "errand-2");
    assert.equal((await first).json.state, "timeout");
  }));

test("12. hub_unavailable: 502 and nothing typed", () =>
  scenario({ login: {} }, async ({ s, page }) => {
    hub.setDown(true);
    const r = await doFill(s);
    assert.equal(r.status, 502);
    assert.deepEqual(r.json, { error: "hub_unavailable" });
    assert.equal(fx.hits["/fill/auth"] || 0, 0);
    assert.equal(await page.locator("input[type=email]").inputValue(), "");
  }));

test("13. proxied requests get 404", () =>
  scenario({ login: {} }, async ({ s }) => {
    let r = await doFill(s, {}, { "X-Real-IP": "1.2.3.4" });
    assert.equal(r.status, 404);
    r = await doFill(s, {}, { Host: "dash.example.com" });
    assert.equal(r.status, 404);
    r = await doFill(s, {}, { "X-Forwarded-Proto": "https" });
    assert.equal(r.status, 404);
    r = await progress(s, "errand-1", { "X-Forwarded-For": "1.2.3.4" });
    assert.equal(r.status, 404);
    assert.equal(hub.hits.release, 0);
    r = await progress(s);
    assert.equal(r.status, 200);
    r = await doFill(s);
    assert.equal(r.status, 200);
    assert.equal(r.json.state, "signed_in");
  }));

test("14. progress during and after a fill", () =>
  scenario({ login: { row: { username: "slow-fixture-marker-7f3a@example.invalid" } } }, async ({ s }) => {
    assert.deepEqual((await progress(s)).json, { errand_id: "errand-1", step: null, state: null });
    const first = doFill(s);
    let p;
    for (let i = 0; i < 100; i++) {
      p = (await progress(s)).json;
      if (p.step === "submitted") break;
      await sleep(50);
    }
    assert.deepEqual(p, { errand_id: "errand-1", step: "submitted", state: null });
    assert.equal((await progress(s, "other")).json.step, null);
    assert.equal((await first).json.state, "timeout");
    p = (await progress(s)).json;
    assert.equal(p.state, "timeout");
    assert.equal(p.step, "submitted");
  }));

test("15. outcome report pauses the login; a 404 report route is harmless", () =>
  scenario({ login: { row: { password: WRONG } } }, async ({ s, page }) => {
    hub.setReport(true);
    const r = await doFill(s);
    assert.equal(r.json.state, "rejected");
    assert.equal(r.json.login_id, hub.loginId(SITE_KEY, "sam"));
    const rep = hub.requests.find((q) => q.route === "/api/logins/result");
    assert.equal(rep.body.state, "rejected");
    assert.equal(rep.body.step, "submitted");
    assert.deepEqual(Object.keys(rep.body).sort(), ["errand_id", "for_principal", "site_key", "site_message", "state", "step"]);
    assert.ok(!JSON.stringify(rep.body).includes(WRONG));
    assert.ok(!JSON.stringify(rep.body).includes("fixture-marker-7f3a"));
    const authBefore = fx.hits["/fill/auth"];
    await page.goto(`${fxBase}/fill/login`);
    const r2 = await doFill(s);
    assert.equal(r2.json.state, "paused");
    assert.equal(fx.hits["/fill/auth"], authBefore);

    // Report route off: the fill still answers, with login_id null.
    hub.reset();
    hub.setLogin(SITE_KEY, "sam", { origin: fxBase, username: USER, password: WRONG });
    const r3 = await doFill(s);
    assert.equal(r3.json.state, "rejected");
    assert.equal(r3.json.login_id, null);
  }));

test("17. secrets never reach the relay's output", async () => {
  await sleep(200);
  const text = allOut.map((o) => o.stdout + o.stderr).join("\n");
  assert.ok(text.length > 0);
  for (const secret of [PASS, TOKEN, WRONG, "fixture-marker-7f3a"]) assert.ok(!text.includes(secret), secret);
  for (const line of text.split("\n").filter(Boolean)) {
    const j = JSON.parse(line);
    for (const k of Object.keys(j)) assert.ok(["ts", "route", "state", "err", "why"].includes(k), `${k} in ${line}`);
    if ("err" in j) assert.equal(j.state, "error");
  }
});

for (const debug of ["pw:api", "*", "pw*", "express,p*"]) test(`18. DEBUG=${debug} refuses to start`, async () => {
  const port = await freePort();
  const out = { stdout: "", stderr: "" };
  const child = spawn(process.execPath, [SERVER], {
    env: { ...process.env, PORT: String(port), HOST: "127.0.0.1", DEBUG: debug },
  });
  child.stdout.on("data", (d) => (out.stdout += d));
  child.stderr.on("data", (d) => (out.stderr += d));
  const code = await Promise.race([
    new Promise((r) => child.once("exit", r)),
    sleep(3000).then(() => "still running"),
  ]);
  if (code === "still running") child.kill();
  assert.equal(code, 78);
  await assert.rejects(fetch(`http://127.0.0.1:${port}/relay/fill/progress`));
  const lines = out.stdout.split("\n").filter(Boolean).map((l) => JSON.parse(l));
  assert.ok(lines.some((l) => l.state === "refused_debug_pw" && l.route === "startup"));
});

test("19. the fill block takes no screenshot", () => {
  const src = fs.readFileSync(SERVER, "utf8");
  const a = src.indexOf("// --- fill (BEGIN)");
  const b = src.indexOf("// --- fill (END)");
  assert.ok(a > 0 && b > a);
  const block = src.slice(a, b);
  assert.ok(!/\b(screenshot|maskedShot|withDetail|classifyNow)\b/.test(block));
});

test("19b. no answer has an image key", () =>
  scenario({ login: {} }, async ({ s }) => {
    const r = await doFill(s);
    assert.ok(!("image" in r.json));
  }));
