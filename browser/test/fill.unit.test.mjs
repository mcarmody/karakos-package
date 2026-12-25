import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  FILL_ADAPTERS_DEFAULT_JSON,
  FILL_STATES,
  FILL_STEPS,
  LOCKED_RE,
  classifyAfterSubmit,
  classifyAmazon,
  classifyAtDeadline,
  PASSKEY_RE,
  PASSKEY_SKIP_DEFAULT_JSON,
  PASSKEY_SKIP_SOURCE,
  isProxied,
  mapReleaseReply,
  releaseCall,
  reportCall,
  scrub,
  siteKeyFrom,
  validateFillBody,
} from "../fill.mjs";
import { startFakeHub } from "./fake-hub.mjs";

const PW = "fixture-marker-7f3a";
const USER = "fixture-marker-7f3a@example.invalid";
const good = { site_key: "example-com", errand_id: "e1", errand_title: "Pay the thing", requester: "main", for_principal: "sam" };

test("states and steps", () => {
  assert.equal(FILL_STATES.length, 13);
  assert.deepEqual(FILL_STATES.slice(0, 3), ["signed_in", "rejected", "locked"]);
  assert.equal(FILL_STATES[12], "rate_limited");
  assert.deepEqual(FILL_STEPS, ["opened", "filled", "submitted", "confirmed"]);
});

test("validateFillBody keeps a good open_url and refuses a bad one", () => {
  assert.equal(validateFillBody({ ...good, open_url: "https://example.com/login" }).open_url, "https://example.com/login");
  for (const bad of ["", "not a url", "ftp://example.com/", "javascript:alert(1)", 7, "https://x.example/" + "a".repeat(2050)]) {
    assert.throws(() => validateFillBody({ ...good, open_url: bad }), /open_url/);
  }
});

test("validateFillBody accepts a good body and ignores extras", () => {
  assert.deepEqual(validateFillBody({ ...good, extra: 1 }), good);
  assert.equal(validateFillBody({ ...good, for_principal: "alex" }).for_principal, "alex");
});

test("validateFillBody names the bad field and never echoes a value", () => {
  const bad = {
    site_key: ["Bad Key", "-x", "", "a".repeat(64), 5],
    errand_id: ["", "x".repeat(201), 7],
    errand_title: ["", "x".repeat(501), null],
    requester: ["", "x".repeat(201), {}],
    for_principal: ["", "x".repeat(65), "a\nb", 7, null],
  };
  for (const [field, values] of Object.entries(bad)) {
    for (const v of values) {
      assert.throws(
        () => validateFillBody({ ...good, [field]: v }),
        (e) => {
          assert.equal(e.code, 400);
          assert.equal(e.message, `Bad request: ${field}`);
          return true;
        },
      );
    }
  }
  assert.throws(() => validateFillBody({ ...good, site_key: PW + " X" }), (e) => !e.message.includes(PW));
  assert.throws(() => validateFillBody(null), (e) => e.code === 400);
});

test("isProxied", () => {
  const h = { host: "127.0.0.1:3030" };
  assert.equal(isProxied(h, 3030), false);
  assert.equal(isProxied({ host: "localhost:3030" }, 3030), false);
  for (const k of ["x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "x-real-ip", "forwarded"]) {
    assert.equal(isProxied({ ...h, [k]: "1.2.3.4" }, 3030), true, k);
  }
  assert.equal(isProxied({ host: "dash.example.com" }, 3030), true);
  assert.equal(isProxied({ host: "127.0.0.1:3031" }, 3030), true);
  assert.equal(isProxied({}, 3030), true);
});

test("scrub", () => {
  assert.equal(scrub("x".repeat(500)).length, 140);
  assert.equal(scrub(`bad ${PW} and ${USER.toUpperCase()}`, [PW, USER]), "bad [hidden] and [hidden]");
  assert.equal(scrub("a\nb\t\u0007c\r\n  d"), "a b c d");
  assert.equal(scrub("  hi  "), "hi");
  assert.equal(scrub(null), "");
  assert.equal(scrub(42), "");
  assert.equal(scrub("abc xyz", ["abc"]), "abc xyz"); // under 4 characters: not a secret
  assert.equal(scrub("a.b+c(d) a.b+c(d)", ["a.b+c(d)"]), "[hidden] [hidden]");
});

test("mapReleaseReply", () => {
  assert.deepEqual(mapReleaseReply(200, { username: "u", password: "p", extra: 1 }), { kind: "creds", username: "u", password: "p" });
  for (const s of ["no_login", "wrong_site", "not_for_agents", "rate_limited"]) {
    assert.deepEqual(mapReleaseReply(200, { state: s, junk: 1 }), { kind: "state", state: s });
  }
  assert.deepEqual(mapReleaseReply(200, { state: "paused", paused_reason: "rejected" }), { kind: "state", state: "paused", paused_reason: "rejected" });
  assert.deepEqual(mapReleaseReply(200, { state: "paused", paused_reason: null }), { kind: "state", state: "paused", paused_reason: null });
  assert.deepEqual(mapReleaseReply(404, null), { kind: "hub_unavailable" });
  assert.deepEqual(mapReleaseReply(500, { error: "open-failed" }), { kind: "hub_unavailable" });
  assert.deepEqual(mapReleaseReply(503, { error: "key-unavailable" }), { kind: "hub_unavailable" });
  assert.deepEqual(mapReleaseReply(200, { state: "mystery" }), { kind: "hub_unavailable" });
  assert.deepEqual(mapReleaseReply(200, { username: "u" }), { kind: "hub_unavailable" });
  assert.deepEqual(mapReleaseReply(200, null), { kind: "hub_unavailable" });
});

test("passkey skip exports", () => {
  assert.deepEqual(JSON.parse(PASSKEY_SKIP_DEFAULT_JSON), ["login-microsoftonline-com"]);
  assert.ok(PASSKEY_SKIP_SOURCE.includes("NotAllowedError"));
  new Function(PASSKEY_SKIP_SOURCE); // parses
  for (const t of ["Use a passkey", "Security key", "Face, fingerprint, PIN", "Windows Hello"]) assert.ok(PASSKEY_RE.test(t), t);
  assert.ok(!PASSKEY_RE.test("Enter password"));
});

test("classifyAfterSubmit", () => {
  const base = { pw: false, user: true, otp: false, captcha: false, error: "", pathChanged: false };
  const c = (o) => classifyAfterSubmit({ ...base, ...o });
  assert.deepEqual(c({ captcha: true, pw: true }), { state: "locked", message: "The site asked for a captcha." });
  assert.deepEqual(c({ pw: true, error: "Too many attempts" }), { state: "locked", message: "Too many attempts" });
  assert.deepEqual(c({ pw: true, error: "Wrong password" }), { state: "rejected", message: "Wrong password" });
  assert.deepEqual(c({ otp: true }), { state: "needs_code", message: "The site sent a code." });
  assert.deepEqual(c({ user: false }), { state: "signed_in", message: "" });
  assert.deepEqual(c({ pathChanged: true }), { state: "signed_in", message: "" });
  assert.equal(c({}), null);
  assert.equal(c({ pw: true }), null);
  assert.equal(c({ pw: true, pathChanged: true }), null);
  // the origin the login was released for
  const at = (o, origin = "https://a.example") => classifyAfterSubmit({ ...base, origin: "https://a.example", ...o }, { origin });
  assert.deepEqual(at({ origin: "https://login.sso.example:8443", pw: true }), {
    state: "unconfirmed",
    message: "Sign-in moved to login.sso.example:8443.",
  });
  assert.equal(at({ origin: "https://b.example", user: true }).state, "unconfirmed");
  assert.equal(at({ origin: "https://b.example", user: false, error: "x" }).state, "unconfirmed");
  assert.equal(at({ pw: true, error: "Wrong password" }).state, "rejected"); // same origin
  assert.deepEqual(at({ pathChanged: true, user: false }), { state: "signed_in", message: "" });
  assert.equal(at({ origin: "https://b.example", user: false, pathChanged: true }).state, "signed_in"); // nothing to read there
  assert.deepEqual(at({ passkey: true }), { state: "unconfirmed", message: "The site asked for a passkey." });
  assert.equal(at({ passkey: true, pw: true }), null); // a password box beats the passkey text
  assert.equal(classifyAfterSubmit({ ...base, origin: "https://b.example", pw: true }), null); // no start origin: unchanged
  assert.equal(c({ error: "oops" }), null); // an error with no password field is not a verdict
  for (const t of ["Account locked", "too many tries", "Try again later", "temporarily blocked", "Verify you are human", "captcha", "suspended", "disabled"]) {
    assert.ok(LOCKED_RE.test(t), t);
  }
  for (const t of ["Incorrect email or password", "Invalid credentials"]) assert.ok(!LOCKED_RE.test(t), t);
});

test("classifyAtDeadline", () => {
  assert.equal(classifyAtDeadline({ pw: true }).state, "timeout");
  assert.equal(classifyAtDeadline({ pw: false }).state, "unconfirmed");
  assert.equal(classifyAtDeadline(null).state, "unconfirmed");
});

test("siteKeyFrom", () => {
  assert.equal(siteKeyFrom("https://www.Example.com/x"), "example-com");
  assert.equal(siteKeyFrom("http://portal.example.org/team/login"), "portal-example-org");
  assert.equal(siteKeyFrom("http://127.0.0.1:3000/"), "127-0-0-1");
  assert.equal(siteKeyFrom("ftp://example.com"), null);
  assert.equal(siteKeyFrom("about:blank"), null);
  assert.equal(siteKeyFrom("nonsense"), null);
});

function tokenFile(value) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "fill-unit-"));
  const p = path.join(dir, "token");
  if (value !== null) fs.writeFileSync(p, value);
  return { dir, p };
}

test("releaseCall against the fake hub", async () => {
  const hub = await startFakeHub({ token: "fixture-marker-7f3a-token" });
  const t = tokenFile("fixture-marker-7f3a-token\n");
  const body = { site_key: "example-com", origin: "https://example.com", errand_id: "e", errand_title: "t", requester: "r", for_principal: "sam" };
  try {
    hub.setLogin("example-com", "sam", { origin: "https://example.com", username: USER, password: PW });
    const r = await releaseCall({ url: hub.url, tokenPath: t.p, body });
    assert.deepEqual(r, { kind: "creds", username: USER, password: PW });
    const req = hub.requests.at(-1);
    assert.equal(req.headers.host, "127.0.0.1:3000");
    assert.equal(req.headers["x-forwarded-for"], undefined);
    assert.equal(req.headers.authorization, "Bearer fixture-marker-7f3a-token");
    assert.deepEqual(req.body, body);

    // The token file is read fresh on every call.
    fs.writeFileSync(t.p, "fixture-marker-7f3a-other");
    assert.deepEqual(await releaseCall({ url: hub.url, tokenPath: t.p, body }), { kind: "hub_unavailable", why: "http_404_no_json" });
    assert.equal(hub.requests.at(-1).headers.authorization, "Bearer fixture-marker-7f3a-other");
    fs.writeFileSync(t.p, "fixture-marker-7f3a-token");
    assert.equal((await releaseCall({ url: hub.url, tokenPath: t.p, body })).kind, "creds");

    // Refusals and a bad Host.
    assert.deepEqual(await releaseCall({ url: hub.url, tokenPath: t.p, body: { ...body, origin: "https://other.example" } }), { kind: "state", state: "wrong_site" });
    assert.equal((await releaseCall({ url: hub.url, tokenPath: t.p, body, hostHeader: "dash.example.com" })).kind, "hub_unavailable");

    // Missing, empty token file; a down hub.
    assert.equal((await releaseCall({ url: hub.url, tokenPath: path.join(t.dir, "nope"), body })).kind, "hub_unavailable");
    fs.writeFileSync(t.p, "  \n");
    const before = hub.requests.length;
    assert.equal((await releaseCall({ url: hub.url, tokenPath: t.p, body })).kind, "hub_unavailable");
    assert.equal(hub.requests.length, before, "no request without a token");
    fs.writeFileSync(t.p, "fixture-marker-7f3a-token");
    hub.setDown(true);
    assert.equal((await releaseCall({ url: hub.url, tokenPath: t.p, body, timeoutMs: 2000 })).kind, "hub_unavailable");
  } finally {
    await hub.close();
    fs.rmSync(t.dir, { recursive: true, force: true });
  }
});

test("reportCall never rejects", async () => {
  const hub = await startFakeHub({ token: "fixture-marker-7f3a-token" });
  const t = tokenFile("fixture-marker-7f3a-token");
  const body = { site_key: "example-com", for_principal: "sam", errand_id: "e", state: "rejected", step: "submitted", site_message: "no" };
  try {
    assert.deepEqual(await reportCall({ url: hub.url, tokenPath: t.p, body }), { login_id: null }); // report route off: 404
    hub.setLogin("example-com", "sam", { origin: "https://example.com", username: USER, password: PW });
    hub.setReport(true);
    assert.deepEqual(await reportCall({ url: hub.url, tokenPath: t.p, body }), { login_id: hub.loginId("example-com", "sam") });
    hub.setDown(true);
    assert.deepEqual(await reportCall({ url: hub.url, tokenPath: t.p, body, timeoutMs: 1000 }), { login_id: null });
    assert.deepEqual(await reportCall({ url: hub.url, tokenPath: path.join(t.dir, "nope"), body }), { login_id: null });
    assert.deepEqual(await reportCall({ url: "http://127.0.0.1:1", tokenPath: t.p, body, timeoutMs: 500 }), { login_id: null });
  } finally {
    await hub.close();
    fs.rmSync(t.dir, { recursive: true, force: true });
  }
});

test("classifyAmazon: every branch", () => {
  assert.deepEqual(classifyAmazon({ state: "needs_captcha" }), { state: "locked", message: "Amazon asked for a captcha." });
  assert.deepEqual(classifyAmazon({ state: "error", message: "Too many attempts. Try again later." }), {
    state: "locked",
    message: "Too many attempts. Try again later.",
  });
  assert.deepEqual(classifyAmazon({ state: "error", message: "Your password is incorrect" }), {
    state: "rejected",
    message: "Your password is incorrect",
  });
  assert.deepEqual(classifyAmazon({ state: "needs_code" }), { state: "needs_code", message: "Amazon sent a sign-in code." });
  assert.deepEqual(classifyAmazon({ state: "needs_approval" }), {
    state: "needs_code",
    message: "Amazon wants approval in its app, or a code.",
  });
  assert.deepEqual(classifyAmazon({ state: "signed_in", name: "Alex" }), { state: "signed_in", message: "" });
  assert.equal(classifyAmazon({ state: "unknown" }), null);
  assert.equal(classifyAmazon(null), null);
  assert.equal(classifyAmazon({}), null);
});

test("the default site-to-adapter map: Amazon only, everything else is generic", () => {
  assert.deepEqual(JSON.parse(FILL_ADAPTERS_DEFAULT_JSON), { "amazon-com": "amazon" });
});

test("the shipped example config states the defaults", () => {
  const example = JSON.parse(fs.readFileSync(new URL("../../config/browser-signin.example.json", import.meta.url), "utf8"));
  assert.deepEqual(example.adapters, JSON.parse(FILL_ADAPTERS_DEFAULT_JSON));
  assert.deepEqual(example.passkey_skip_sites, JSON.parse(PASSKEY_SKIP_DEFAULT_JSON));
});
