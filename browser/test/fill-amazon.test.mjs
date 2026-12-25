// /relay/fill on Amazon: a local fake Amazon, a locally launched Chromium, a fake dashboard. Fixture strings only.
// Never a real site or a real login. The harness is copied from fill.test.mjs on purpose: importing a test file
// would run it.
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
const SITE_KEY = "amazon-com";
const ERRAND = {
  errand_id: "fixture-errand-1",
  errand_title: "Order the fixture item",
  requester: "main",
  for_principal: "sam",
};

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
const errBox = (m) => `<div id="auth-error-message-box">${m}</div>`;
const html = (res, body) => {
  res.writeHead(200, { "Content-Type": "text/html" });
  res.end(body);
};
const redirect = (res, to) => {
  res.writeHead(303, { Location: to });
  res.end();
};
const form = (req) =>
  new Promise((r) => {
    let b = "";
    req.on("data", (c) => (b += c));
    req.on("end", () => r(Object.fromEntries(new URLSearchParams(b))));
  });

// --- fake Amazon -------------------------------------------------------------
const fake = { interstitial: false, passed: false, signedIn: false, approved: false, hits: {} };
const resetFake = (over = {}) => Object.assign(fake, { interstitial: false, passed: false, signedIn: false, approved: false, hits: {} }, over);
let fakeServer;
let fakeBase;

async function fakeHandler(req, res) {
  const p = new URL(req.url, "http://x").pathname;
  fake.hits[p] = (fake.hits[p] || 0) + 1;
  if (p === "/ap/signin") {
    if (fake.signedIn) return redirect(res, "/signed");
    if (fake.interstitial && !fake.passed) return html(res, fixture("interstitial.html"));
    return html(res, fixture("email.html"));
  }
  if (p === "/continue") {
    fake.passed = true;
    return redirect(res, "/home");
  }
  if (p === "/home") return html(res, fixture("home.html").replace("{{HELLO}}", "Hello, sign in"));
  if (p === "/signed") return html(res, fixture("home.html").replace("{{HELLO}}", "Hello, Alex Smith"));
  if (p === "/ap/cvf/approve") return html(res, fixture("approval.html"));
  if (p === "/ap/email") {
    const f = await form(req);
    return html(res, fixture("password.html").replace("{{EMAIL}}", f.email).replace("{{ERRBOX}}", ""));
  }
  if (p === "/ap/pw") {
    const f = await form(req);
    const e = f.email;
    if (e.startsWith("slow")) await sleep(1500);
    if (e.startsWith("wrongpw")) {
      return html(res, fixture("password.html").replace("{{EMAIL}}", e).replace("{{ERRBOX}}", errBox("Your password is incorrect")));
    }
    if (e.startsWith("otp")) return html(res, fixture("otp.html").replace("{{ERRBOX}}", ""));
    if (e.startsWith("captcha")) return html(res, fixture("captcha.html"));
    if (e.startsWith("approve")) return redirect(res, "/ap/cvf/approve");
    if (e.startsWith("unknown")) return html(res, fixture("unknown.html"));
    if (f.password === PASS) return redirect(res, "/signed");
    return html(res, fixture("password.html").replace("{{EMAIL}}", e).replace("{{ERRBOX}}", errBox("Your password is incorrect")));
  }
  res.writeHead(404);
  res.end("nope");
}

// --- harness -----------------------------------------------------------------
let chrome;
let cdp;
let ctx;
let cdpPort;
let hub;
let tokenDir;
let tokenPath;
const allOut = []; // every relay's captured output, for the leak check

before(async () => {
  fakeServer = http.createServer((q, s) => fakeHandler(q, s).catch(() => s.end()));
  await new Promise((r) => fakeServer.listen(0, "127.0.0.1", r));
  fakeBase = `http://127.0.0.1:${fakeServer.address().port}`;
  hub = await startFakeHub({ token: TOKEN });
  tokenDir = fs.mkdtempSync(path.join(os.tmpdir(), "fill-amazon-test-"));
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
  fakeServer?.closeAllConnections();
  await new Promise((r) => fakeServer.close(r));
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
    SIGNIN_URL: `${fakeBase}/ap/signin`,
    LOGINS_RELEASE_URL: hub.url,
    LOGINS_RELEASE_TOKEN_PATH: tokenPath,
    FILL_TIMEOUT_MS: "4000",
    BROWSER_SIGNIN_CONFIG: path.join(tokenDir, "browser-signin.json"),
    ...extraEnv,
  };
  delete env.RELEASE_HOST_HEADER;
  delete env.DASHBOARD_PORT;
  delete env.LOGINS_BROWSER_URL;
  delete env.FILL_ADAPTERS; // the default map sends amazon-com to the amazon adapter
  delete env.PASSKEY_SKIP_SITES;
  delete env.DEBUG;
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
  return { base, port, out, stop };
}

// node:http, not fetch, so a Host header can be set. Resolves {status, text, json}.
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

const doFill = (s, over = {}) => rawReq(s, "POST", "/relay/fill", { json: { site_key: SITE_KEY, ...ERRAND, ...over } });

async function openTab(url) {
  const page = await ctx.newPage();
  await page.goto(url, { waitUntil: "load" });
  return page;
}

// One case: a fresh hub and fake, a relay, the Amazon tab (after `fake` is set); everything closed afterwards.
async function scenario({ login, relayEnv, fake: setup } = {}, fn) {
  hub.reset();
  resetFake(setup);
  if (login !== undefined) {
    hub.setLogin(SITE_KEY, "sam", { origin: fakeBase, username: USER, password: PASS, ...login });
  }
  const s = await start(relayEnv);
  try {
    const page = await openTab(`${fakeBase}/ap/signin`);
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

// --- cases -------------------------------------------------------------------

test("1. signed_in after email and password", () =>
  scenario({ login: { username: USER } }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.status, 200);
    assert.equal(r.json.state, "signed_in", r.text);
    assert.equal(r.json.step, "confirmed");
    assert.equal(r.json.login_id, null);
    assert.equal(r.json.errand_id, ERRAND.errand_id);
    noSecrets(r.text);
    assert.equal(hub.hits.release, 1);
    assert.equal(fake.hits["/ap/pw"], 1);
    await sleep(100);
    const out = s.out.stdout + s.out.stderr;
    assert.ok(out.length > 0);
    noSecrets(out);
  }));

test("2. interstitial is cleared, then signed_in", () =>
  scenario({ login: {}, fake: { interstitial: true } }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "signed_in", r.text);
    assert.equal(fake.hits["/continue"], 1);
    noSecrets(r.text);
  }));

test("3. already signed in: signed_in with no release", () =>
  scenario({ login: {}, fake: { signedIn: true } }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "signed_in", r.text);
    assert.equal(r.json.step, "confirmed");
    assert.equal(hub.hits.release, 0);
    assert.equal(fake.hits["/ap/pw"] || 0, 0);
  }));

test("4. rejected: the site's words, password field cleared", () =>
  scenario({ login: { username: "wrongpw-" + USER } }, async ({ s, page }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "rejected", r.text);
    assert.equal(r.json.site_message, "Your password is incorrect");
    assert.equal(r.json.step, "submitted");
    assert.ok(!r.text.includes(PASS));
    assert.equal(await page.locator("input[type=password]").inputValue(), "");
  }));

test("5a. OTP page gives needs_code", () =>
  scenario({ login: { username: "otp-" + USER } }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "needs_code", r.text);
    assert.equal(r.json.site_message, "Amazon sent a sign-in code.");
    noSecrets(r.text);
  }));

test("5b. captcha gives locked", () =>
  scenario({ login: { username: "captcha-" + USER } }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "locked", r.text);
    assert.equal(r.json.site_message, "Amazon asked for a captcha.");
  }));

test("5c. approval page gives needs_code with the approval words", () =>
  scenario({ login: { username: "approve-" + USER } }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "needs_code", r.text);
    assert.equal(r.json.site_message, "Amazon wants approval in its app, or a code.");
  }));

test("5d. unreadable page at the deadline gives unconfirmed", () =>
  scenario({ login: { username: "unknown-" + USER } }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "unconfirmed", r.text);
    assert.equal(r.json.step, "submitted");
  }));

test("6. a slow site still answers signed_in within the budget", () =>
  scenario({ login: { username: "slow-" + USER } }, async ({ s }) => {
    const t0 = Date.now();
    const r = await doFill(s);
    assert.equal(r.json.state, "signed_in", r.text);
    assert.ok(Date.now() - t0 < 8000);
  }));

test("7. wrong_site: nothing typed on Amazon", () =>
  scenario({ login: { origin: "http://other.example.invalid" } }, async ({ s }) => {
    const r = await doFill(s);
    assert.equal(r.json.state, "wrong_site", r.text);
    assert.equal(fake.hits["/ap/pw"] || 0, 0);
    assert.equal(fake.hits["/ap/email"] || 0, 0);
  }));

test("8. a rejected login pauses: the next fill answers paused, nothing typed", () =>
  scenario({ login: { username: "wrongpw-" + USER } }, async ({ s }) => {
    hub.setReport(true);
    const r1 = await doFill(s);
    assert.equal(r1.json.state, "rejected", r1.text);
    assert.equal(r1.json.login_id, hub.loginId(SITE_KEY, "sam"));
    const hitsBefore = fake.hits["/ap/pw"];
    const r2 = await doFill(s);
    assert.equal(r2.json.state, "paused", r2.text);
    assert.equal(fake.hits["/ap/pw"], hitsBefore);
  }));

test("9. the Amazon tab is used, never another site's tab", () =>
  scenario({ login: {} }, async ({ s, page }) => {
    // The same server under another host name, so the tab is another site's.
    const otherUrl = `${fakeBase.replace("127.0.0.1", "localhost")}/home`;
    const other = await openTab(otherUrl);
    const r = await doFill(s);
    assert.equal(r.json.state, "signed_in", r.text);
    assert.equal(other.url(), otherUrl);
    assert.ok(page.url().endsWith("/signed"));
  }));

const waitForStatus = async (s) => {
  let st = null;
  for (let i = 0; i < 100; i++) {
    st = (await rawReq(s, "GET", "/relay/status")).json;
    if (st.state !== "working") break;
    await sleep(100);
  }
  return st;
};

test("10. a code is typed with /relay/code and never comes back", async () => {
  hub.reset();
  resetFake();
  hub.setLogin(SITE_KEY, "sam", { origin: fakeBase, username: "otp-" + USER, password: PASS });
  const s = await start({});
  try {
    await openTab(`${fakeBase}/ap/signin`);
    assert.equal((await doFill(s)).json.state, "needs_code");
    const code = await rawReq(s, "POST", "/relay/code", { json: { code: "918273" } });
    assert.equal(code.status, 202, code.text);
    const st = await waitForStatus(s);
    assert.ok(!JSON.stringify(st).includes("918273"));
    await sleep(100);
    const out = s.out.stdout + s.out.stderr;
    for (const secret of ["918273", PASS, USER]) assert.ok(!out.includes(secret), secret);
  } finally {
    await s.stop();
    for (const p of ctx.pages()) if (/^https?:/.test(p.url())) await p.close().catch(() => {});
  }
});

test("11. a status read takes no image of a page with a password box", async () => {
  hub.reset();
  resetFake();
  const s = await start({});
  try {
    const page = await openTab(`${fakeBase}/ap/signin`);
    await page.setContent('<input type="password" value="x">');
    const withBox = (await rawReq(s, "GET", "/relay/status")).json;
    assert.equal(withBox.state, "unknown");
    assert.equal(withBox.image, "");
    await page.setContent("<p>nothing to hide</p>");
    const without = (await rawReq(s, "GET", "/relay/status")).json;
    assert.equal(without.state, "unknown");
    assert.ok(without.image.length > 0);
  } finally {
    await s.stop();
    for (const p of ctx.pages()) if (/^https?:|^about:/.test(p.url())) await p.close().catch(() => {});
  }
});

test("12. the other routes are loopback only, and the pages left out are not served", async () => {
  const s = await start({});
  try {
    for (const [method, route] of [["GET", "/relay/status"], ["POST", "/relay/code"]]) {
      const r = await rawReq(s, method, route, {
        json: method === "POST" ? { code: "123456" } : undefined,
        headers: { "X-Forwarded-For": "203.0.113.5" },
      });
      assert.equal(r.status, 404, route);
    }
    for (const route of ["/relay", "/relay/card", "/relay/remote", "/relay/login", "/relay/captcha"]) {
      assert.equal((await rawReq(s, "GET", route)).status, 404, route);
      assert.equal((await rawReq(s, "POST", route, { json: {} })).status, 404, route);
    }
  } finally {
    await s.stop();
  }
});

test("secrets never reach the relay's output", async () => {
  await sleep(200);
  const text = allOut.map((o) => o.stdout + o.stderr).join("\n");
  assert.ok(text.length > 0);
  for (const secret of [PASS, WRONG, TOKEN, USER]) assert.ok(!text.includes(secret), secret);
  for (const line of text.split("\n").filter(Boolean)) {
    const j = JSON.parse(line);
    for (const k of Object.keys(j)) assert.ok(["ts", "route", "state", "err"].includes(k), `${k} in ${line}`);
  }
});
