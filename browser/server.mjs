// Browser sign-in service: fills a saved login into the house browser (Steel) over CDP.
// The dashboard releases the login for the tab's origin; this process types it, submits and answers with a
// closed result state. Secrets rule: passwords and one-time codes are never logged, stored or returned.
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import {
  classifyAfterSubmit,
  PASSKEY_RE,
  PASSKEY_SKIP_DEFAULT_JSON,
  PASSKEY_SKIP_SOURCE,
  classifyAmazon,
  classifyAtDeadline,
  FILL_ADAPTERS_DEFAULT_JSON,
  isProxied,
  releaseCall,
  reportCall,
  scrub as fillScrub,
  siteKeyFrom,
  validateFillBody,
} from "./fill.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const env = process.env;
// Where the install lives, in the same order as lib/paths.py.
const WORKSPACE = env.KARAKOS_HOME || env.WORKSPACE_ROOT || path.join(HERE, "..");
const DASHBOARD_PORT = env.DASHBOARD_PORT || "3000";
// The dashboard looks for this service at LOGINS_BROWSER_URL, so its port is the port to listen on.
const portOf = (url) => {
  try {
    return new URL(url).port || null;
  } catch {
    return null;
  }
};
const PORT = Number(env.PORT ?? portOf(env.LOGINS_BROWSER_URL) ?? 3030);
const HOST = env.HOST || "127.0.0.1";
// Steel's CDP websocket. STEEL_PORT is where the browser container is published on loopback.
const CDP_URL = env.CDP_URL || env.BROWSER_CDP_URL || `ws://127.0.0.1:${env.STEEL_PORT || "3300"}/`;
const SIGNIN_URL =
  env.SIGNIN_URL ||
  "https://www.amazon.com/ap/signin?openid.pape.max_auth_age=0&openid.return_to=https%3A%2F%2Fwww.amazon.com%2F%3Fref_%3Dnav_signin&openid.identity=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0%2Fidentifier_select&openid.assoc_handle=usflex&openid.mode=checkid_setup&openid.claimed_id=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0%2Fidentifier_select&openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0";
// The playwright-core this folder installs (package.json); PLAYWRIGHT_CORE points somewhere else.
const PLAYWRIGHT_CORE = env.PLAYWRIGHT_CORE || "playwright-core";
const STEP_TIMEOUT_MS = Number(env.STEP_TIMEOUT_MS ?? 30000);
// Saved-login fill (/relay/fill): the dashboard's release route, its bearer token file, the fill deadline.
// The dashboard is called directly on loopback, and it checks that the Host header says so.
const LOGINS_RELEASE_URL = env.LOGINS_RELEASE_URL || `http://127.0.0.1:${DASHBOARD_PORT}`;
const LOGINS_RELEASE_TOKEN_PATH =
  env.LOGINS_RELEASE_TOKEN_PATH ||
  path.join(env.SECRETS_DIR || path.join(WORKSPACE, "config", "secrets"), "logins-release-token");
const FILL_TIMEOUT_MS = Number(env.FILL_TIMEOUT_MS ?? 45000);
const RELEASE_HOST_HEADER = env.RELEASE_HOST_HEADER || `127.0.0.1:${DASHBOARD_PORT}`;
// The site-to-adapter map and the passkey-skip sites: config/browser-signin.json, overridden by the
// environment. A missing or unreadable file, or a value of the wrong shape, keeps the default.
const CONFIG_PATH = env.BROWSER_SIGNIN_CONFIG || path.join(WORKSPACE, "config", "browser-signin.json");
const fileConfig = (() => {
  try {
    const v = JSON.parse(fs.readFileSync(CONFIG_PATH, "utf8"));
    return v && typeof v === "object" ? v : {};
  } catch {
    return {};
  }
})();
const isMap = (v) => !!v && typeof v === "object" && !Array.isArray(v);
const parseEnv = (name) => {
  try {
    return JSON.parse(env[name]);
  } catch {
    return undefined; // unset or unparseable: ignored
  }
};
const FILL_ADAPTERS =
  [parseEnv("FILL_ADAPTERS"), fileConfig.adapters].find(isMap) ?? JSON.parse(FILL_ADAPTERS_DEFAULT_JSON);
// Sites whose sign-in opens a passkey prompt Steel cannot answer: navigator.credentials.get is made to reject.
const PASSKEY_SKIP_SITES =
  [parseEnv("PASSKEY_SKIP_SITES"), fileConfig.passkey_skip_sites].find(Array.isArray) ??
  JSON.parse(PASSKEY_SKIP_DEFAULT_JSON);

// Selectors and URL hints: every Amazon-specific string lives here so it is easy to fix.
const SEL = {
  interstitialButtonName: /continue shopping/i,
  email: "#ap_email_login, #ap_email, input[name=email]",
  continueBtn: "#continue, #ap_email_login ~ input[type=submit], form input[type=submit]",
  password: "#ap_password, input[type=password]",
  submit: "#signInSubmit, form input[type=submit]",
  hello: "#nav-link-accountList-nav-line-1",
  otp: "#auth-mfa-otpcode",
  otpSubmit: "#auth-signin-button",
  captchaInput: "#auth-captcha-guess",
  captchaImage: "#auth-captcha-image",
  errorBox: "#auth-error-message-box",
};

const APPROVAL_URL_HINTS = ["/ap/cvf/", "transactionapproval"];

const MAX_BODY = 8 * 1024;
// States whose stored result is returned by /relay/status. Others (approval, unknown) are re-read live.
const STICKY_STATES = new Set(["signed_in", "error", "needs_code", "needs_captcha"]);
const RESULT_TTL_MS = 10 * 60 * 1000;

const { chromium } = createRequire(import.meta.url)(PLAYWRIGHT_CORE);

let busy = false;
// Last finished step result, kept so a dropped HTTP request cannot lose it. Holds only what the
// step returned to the client (state, name, image); never the password or a code.
let lastResult = null;

const ts = () => new Date().toISOString();
const logLine = (route, state, extra) => console.log(JSON.stringify({ ts: ts(), route, state, ...extra }));
const EMPTY_RAW = { url: "", fullUrl: "", hello: "", error: "" };

// Playwright's DEBUG=pw:api prints every fill("...") value, password included, and so does any wildcard that
// reaches it (`*`, `pw*`). Refuse to run under either.
const debugsPlaywright = (value) =>
  value.split(/[\s,]+/).some((t) => {
    if (!t || t.startsWith("-")) return false;
    const [head, ...rest] = t.split("*");
    return head.startsWith("pw:") || (rest.length > 0 && "pw:".startsWith(head));
  });
if (debugsPlaywright(env.DEBUG || "")) {
  logLine("startup", "refused_debug_pw");
  process.exit(78);
}

function send(res, code, obj, headers = {}) {
  const isJson = !Buffer.isBuffer(obj);
  res.writeHead(code, {
    "Content-Type": isJson ? "application/json" : "text/html; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    ...headers,
  });
  res.end(isJson ? JSON.stringify(obj) : obj);
}

class HttpError extends Error {
  constructor(code, msg) {
    super(msg);
    this.name = "HttpError";
    this.code = code;
  }
}

function readJson(req, max = MAX_BODY) {
  return new Promise((resolve, reject) => {
    const ct = String(req.headers["content-type"] || "").toLowerCase();
    if (!ct.startsWith("application/json")) return reject(new HttpError(415, "JSON only"));
    if (Number(req.headers["content-length"]) > max) return reject(new HttpError(413, "Body too large"));
    let size = 0;
    let dead = false;
    const chunks = [];
    req.on("data", (c) => {
      if (dead) return;
      size += c.length;
      if (size > max) {
        dead = true;
        chunks.length = 0;
        reject(new HttpError(413, "Body too large"));
        return;
      }
      chunks.push(c);
    });
    req.on("end", () => {
      if (dead) return;
      try {
        const v = JSON.parse(Buffer.concat(chunks).toString("utf8"));
        if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error("shape");
        resolve(v);
      } catch {
        reject(new HttpError(400, "Invalid JSON"));
      }
    });
    req.on("error", () => reject(new HttpError(400, "Read failed")));
  });
}

// --- browser helpers -------------------------------------------------------

// Connects to Steel, runs `fn` on the page `pick(ctx)` chooses (default: the context's first page).
async function withPage(fn, pick) {
  const browser = await chromium.connectOverCDP(CDP_URL);
  try {
    const ctx = browser.contexts()[0] ?? (await browser.newContext());
    const page = pick ? await pick(ctx) : (ctx.pages()[0] ?? (await ctx.newPage()));
    if (page) page.setDefaultTimeout(STEP_TIMEOUT_MS);
    return await fn(page);
  } finally {
    await browser.close().catch(() => {}); // disconnects; does not close Steel's browser
  }
}

async function snapshot(page) {
  return page.evaluate(
    (sel) => {
      const vis = (s) => {
        const el = document.querySelector(s);
        if (!el || !el.getClientRects().length) return null;
        return getComputedStyle(el).visibility === "hidden" ? null : el;
      };
      const err = vis(sel.errorBox);
      const hello = document.querySelector(sel.hello);
      return {
        url: location.pathname,
        fullUrl: location.href,
        email: !!vis(sel.email),
        pw: !!vis(sel.password),
        otp: !!vis(sel.otp),
        captcha: !!vis(sel.captchaInput),
        error: err ? (err.innerText || "").trim().slice(0, 200) : "",
        hello: hello ? (hello.innerText || "").trim() : "",
      };
    },
    {
      errorBox: SEL.errorBox,
      hello: SEL.hello,
      email: SEL.email,
      password: SEL.password,
      otp: SEL.otp,
      captchaInput: SEL.captchaInput,
    },
  );
}

function classifyRaw(raw) {
  if (raw.captcha) return { state: "needs_captcha" };
  if (raw.error) return { state: "error", message: raw.error };
  if (raw.otp) return { state: "needs_code" };
  const u = String(raw.fullUrl).toLowerCase();
  if (!raw.pw && !raw.email && APPROVAL_URL_HINTS.some((h) => u.includes(h))) return { state: "needs_approval" };
  const m = /^hello,\s*(\S+)/i.exec(raw.hello || "");
  if (m && m[1].toLowerCase() !== "sign") return { state: "signed_in", name: m[1] };
  return { state: "unknown" };
}

// No image of the page is ever taken while a password box is on it.
const passwordShowing = async (page, raw) =>
  raw.pw ||
  (await page.locator("input[type=password]").filter(VISIBLE).count().catch(() => 1)) > 0 ||
  !!(await shadowRead(page)).pw;

const shot = async (take) => {
  try {
    return (await take()).toString("base64");
  } catch {
    return "";
  }
};

async function withDetail(page, c, raw) {
  if (c.state === "needs_captcha") {
    c.image = (await passwordShowing(page, raw))
      ? ""
      : await shot(() => page.locator(SEL.captchaImage).first().screenshot({ type: "jpeg", quality: 70, timeout: 5000 }));
  } else if (c.state === "unknown") {
    c.url = raw.url;
    c.image = (await passwordShowing(page, raw))
      ? ""
      : await shot(() => page.screenshot({ type: "jpeg", quality: 40, timeout: 5000 }));
  }
  return { ...c, ts: ts() };
}

// Poll until stop(raw, classified) or the deadline; navigations can destroy the context mid-read.
async function settle(page, stop) {
  const deadline = Date.now() + STEP_TIMEOUT_MS;
  let raw = null;
  for (;;) {
    try {
      raw = await snapshot(page);
      if (stop(raw, classifyRaw(raw))) break;
    } catch {
      raw = null;
    }
    if (Date.now() >= deadline) break;
    await new Promise((r) => setTimeout(r, 250));
  }
  return raw ?? (await snapshot(page).catch(() => EMPTY_RAW));
}

async function classifyNow(page, waitForResult) {
  const raw = waitForResult
    ? await settle(page, (_r, c) => c.state !== "unknown")
    : await snapshot(page).catch(() => EMPTY_RAW);
  return withDetail(page, classifyRaw(raw), raw);
}

async function clearInterstitial(page) {
  const btn = page.getByRole("button", { name: SEL.interstitialButtonName }).first();
  if (await btn.isVisible().catch(() => false)) {
    await btn.click();
    await page.waitForLoadState("domcontentloaded").catch(() => {});
    return true;
  }
  return false;
}

const doCode = (code) =>
  withPage(async (page) => {
    await page.fill(SEL.otp, code);
    await page.click(SEL.otpSubmit);
    await page.waitForLoadState("domcontentloaded").catch(() => {});
    return classifyNow(page, true);
  });

const doStatus = () => withPage((page) => classifyNow(page, false));

// --- fill (BEGIN) ------------------------------------------------------------
// Saved-login fill: this service asks the dashboard to release a login for the tab's origin, types it, submits,
// reads the outcome and answers with a closed state. Secrets rules: the username and password live in
// locals only, are zeroed in `finally`, never logged, and every site message goes through `scrub`.
// This block never captures the page as an image: an image of a sign-in page can hold a typed value.

const fillRun = { errand_id: "", step: null, state: null, at: 0 }; // in memory only, never persisted
const FILL_RUN_TTL_MS = 10 * 60 * 1000;
const FILL_MESSAGES = {
  no_login: "Nothing is saved for this site.",
  wrong_site: "The page is not the saved login's site.",
  not_for_agents: "This login is not for agents.",
  rate_limited: "Too many sign-ins this hour. Wait.",
};
const GENERIC_USER_SELS = [
  "input[type=email]",
  "input[autocomplete=username]",
  "input[name*=user i]",
  "input[name*=email i]",
  "input[name*=login i]",
  "input[id*=user i]",
  "input[id*=email i]",
].map((x) => `${x}:not([type=password])`);
const GENERIC_ERROR_SEL = "[role=alert], .error, .errors, .alert-danger, [class*=error i], [id*=error i]";
const GENERIC_OTP_SEL =
  "input[autocomplete=one-time-code], input[name*=otp i], input[name*=code i], input[name*=token i]";
const GENERIC_CAPTCHA_SEL = "iframe[src*=recaptcha], iframe[src*=hcaptcha], [class*=captcha i]";
const VISIBLE = { visible: true };
const noWait = { noWaitAfter: true, timeout: 5000 }; // a submit that starts a slow navigation must not hold the fill

const genPw = (page) => page.locator("input[type=password]").filter(VISIBLE).first();

async function genUser(page) {
  for (const sel of GENERIC_USER_SELS) {
    const l = page.locator(sel).filter(VISIBLE).first();
    if ((await l.count()) > 0) return l;
  }
  // The visible text input nearest before the password field in DOM order (else the first one).
  const idx = await page.evaluate(() => {
    const shown = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
    const texts = Array.prototype.slice.call(document.querySelectorAll("input[type=text]"));
    const pw = Array.prototype.find.call(document.querySelectorAll("input[type=password]"), shown);
    let best = -1;
    texts.forEach((el, i) => {
      if (!shown(el)) return;
      if (!pw) {
        if (best < 0) best = i;
      } else if (el.compareDocumentPosition(pw) & Node.DOCUMENT_POSITION_FOLLOWING) best = i;
    });
    return best;
  });
  return idx >= 0 ? page.locator("input[type=text]").nth(idx) : null;
}

// Second route for a form the light-DOM lookups cannot see (a closed shadow root: Playwright locators and
// document.querySelectorAll stop at it). CDP's DOM.getDocument with pierce:true walks closed roots too, so
// the visible username and password inputs come back as backend node ids. Read-only; nothing is focused here.
// Returns {pw, user} (backend node ids or null) from `cdp`, an open CDP session on the page.
async function shadowFields(cdp) {
  const { root } = await cdp.send("DOM.getDocument", { depth: -1, pierce: true });
  const inputs = [];
  const walk = (n) => {
    if (n.nodeName === "INPUT") inputs.push(n);
    for (const c of [...(n.children || []), ...(n.shadowRoots || []), ...(n.contentDocument ? [n.contentDocument] : [])]) walk(c);
  };
  walk(root);
  const shown = (n) => cdp.send("DOM.getBoxModel", { backendNodeId: n.backendNodeId }).then(() => true, () => false);
  const typeOf = (n) => {
    const a = n.attributes || [];
    const i = a.indexOf("type");
    return (i >= 0 ? a[i + 1] : "text").toLowerCase();
  };
  let pw = null;
  let user = null;
  for (const n of inputs) {
    const t = typeOf(n);
    if (t === "password") {
      if (!pw && (await shown(n))) pw = n.backendNodeId;
    } else if ((t === "text" || t === "email") && !pw && (await shown(n))) user = n.backendNodeId; // nearest before the password
  }
  return { pw, user };
}

// Opens a CDP session on the page for one shadow-route step and always detaches it.
async function withShadow(page, fn) {
  const cdp = await page.context().newCDPSession(page);
  try {
    return await fn(cdp);
  } finally {
    await cdp.detach().catch(() => {});
  }
}
const shadowRead = (page) => withShadow(page, shadowFields).catch(() => ({ pw: null, user: null }));

// Types into one shadow input: focus it by node id, select what is there, insert the text. The value goes to
// the browser only; it is not logged or returned.
async function shadowType(page, cdp, id, text) {
  await cdp.send("DOM.focus", { backendNodeId: id });
  await page.keyboard.press("Control+A");
  await cdp.send("Input.insertText", { text });
}

// Empties a password field. A site that is slow to answer a submit leaves a navigation pending, and every
// page read or write (even a raw Runtime.evaluate) then waits for it. So on a miss cancel the pending
// navigation (Page.stopLoading; the old form stays up) and clear again.
async function clearField(page, sel) {
  const field = page.locator(sel).filter(VISIBLE).first();
  try {
    await field.fill("", { timeout: 1000 });
    return;
  } catch {}
  try {
    const cdp = await page.context().newCDPSession(page);
    try {
      await cdp.send("Page.stopLoading");
    } finally {
      await cdp.detach().catch(() => {});
    }
    await field.fill("", { timeout: 2000 });
  } catch {}
}

// Which button sends the form. A page can hold other submit buttons before it (a language menu, say), and the
// real "Sign in" can be type=button. So: a button that says it signs in, in the field's own form and then
// anywhere; else a submit button of that form that opens no menu; else Enter in the field.
const SUBMIT_TEXT = "^(sign ?in|log ?in|continue|next|submit)$";
async function genSubmit(page, lastField) {
  const found = await lastField.evaluateHandle((field, text) => {
    const re = new RegExp(text, "i");
    const shown = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden" && !el.disabled;
    const label = (el) => (el.tagName === "INPUT" ? el.value : el.innerText || el.getAttribute("aria-label") || "").trim();
    const menu = (el) => el.hasAttribute("aria-haspopup") || el.hasAttribute("aria-expanded");
    const list = (root) =>
      Array.prototype.filter.call(root.querySelectorAll("button, input[type=submit], input[type=button], [role=button]"), (el) => shown(el) && !menu(el));
    const own = field.form ? list(field.form) : [];
    const sends = (el) => el.type === "submit";
    const named = (els) => els.find((el) => re.test(label(el)) && sends(el)) || els.find((el) => re.test(label(el)));
    return named(own) || own.find(sends) || named(list(document)) || null;
  }, SUBMIT_TEXT);
  const btn = found.asElement();
  if (btn) await btn.click(noWait);
  else await lastField.press("Enter", noWait);
}

const hostOf = (u) => {
  try {
    return new URL(u).host;
  } catch {
    return "";
  }
};
const AMAZON_CAPTCHA_MSG = "Amazon asked for a captcha.";
const amazonDone = (state, message = "", step = null) => ({ ready: false, done: { state, message, step } });

// The fill for a form that sits in a closed shadow root: type by node id, submit with Enter (a click needs a
// light-DOM button). A username-only first step is submitted, then the password box is waited for.
async function shadowFill(page, username, password, mark) {
  return withShadow(page, async (cdp) => {
    let f = await shadowFields(cdp);
    if (f.pw) {
      if (f.user) await shadowType(page, cdp, f.user, username);
      await shadowType(page, cdp, f.pw, password);
      mark("filled");
      await page.keyboard.press("Enter");
      mark("submitted");
      return {};
    }
    if (!f.user) return { abort: "form_not_found" };
    await shadowType(page, cdp, f.user, username);
    mark("filled");
    await page.keyboard.press("Enter");
    mark("submitted");
    const deadline = Date.now() + Math.min(15000, FILL_TIMEOUT_MS);
    while (!f.pw && Date.now() < deadline) {
      await page.waitForTimeout(250);
      f = await shadowFields(cdp).catch(() => ({ pw: null, user: null }));
    }
    if (!f.pw) return { abort: "form_not_found", message: "The password field did not appear." };
    await shadowType(page, cdp, f.pw, password);
    await page.keyboard.press("Enter");
    return {};
  });
}

const ADAPTERS = {
  // Amazon (site key amazon-com): the sign-in page is reached and read before any login is released.
  amazon: {
    async pick(ctx) {
      const pages = ctx.pages();
      const signin = new URL(SIGNIN_URL).host;
      const same = pages.find((p) => hostOf(p.url()) === signin);
      return same ?? pages[0] ?? (await ctx.newPage());
    },
    async reach(page) {
      try {
        await page.goto(SIGNIN_URL, { waitUntil: "domcontentloaded" });
        if (await clearInterstitial(page)) await page.goto(SIGNIN_URL, { waitUntil: "domcontentloaded" });
      } catch {
        return { ready: false, why: "timeout" };
      }
      // Already signed in: answer now, release nothing.
      const early = classifyRaw(await snapshot(page).catch(() => EMPTY_RAW));
      if (early.state === "signed_in") return amazonDone("signed_in", "", "confirmed");
      const gotEmail = await page.waitForSelector(SEL.email, { state: "visible" }).then(() => true, () => false);
      if (gotEmail) return { ready: true };
      const c = classifyRaw(await snapshot(page).catch(() => EMPTY_RAW));
      if (c.state === "signed_in") return amazonDone("signed_in", "", "confirmed");
      if (c.state === "needs_captcha") return amazonDone("locked", AMAZON_CAPTCHA_MSG);
      return { ready: false, why: "no_form" };
    },
    async fill(page, username, password, mark) {
      await page.locator(SEL.email).first().fill(username);
      await page.locator(SEL.continueBtn).first().click(noWait);
      mark("filled");
      const raw = await settle(page, (r, c) => r.pw || c.state !== "unknown");
      if (!raw.pw) {
        const m = classifyAmazon(classifyRaw(raw));
        if (m) return { abort: m.state, message: m.message };
        return { abort: "form_not_found", message: "Amazon's sign-in page did not show a password box." };
      }
      await page.locator(SEL.password).first().fill(password);
      await page.locator(SEL.submit).first().click(noWait);
      mark("submitted");
      await page.waitForLoadState("domcontentloaded").catch(() => {});
      return {};
    },
    // Polls the page until it says something final, or the deadline. The name `confirm` is what doFill checks for.
    async confirm(page) {
      const deadline = Date.now() + FILL_TIMEOUT_MS;
      let last = null;
      for (;;) {
        try {
          const read = snapshot(page);
          read.catch(() => {});
          const raw = await Promise.race([read, new Promise((r) => setTimeout(() => r(null), 750))]);
          if (raw) {
            last = raw;
            const m = classifyAmazon(classifyRaw(raw));
            if (m) return m;
          }
        } catch {
          // a navigation destroyed the context mid-read: read again
        }
        if (Date.now() >= deadline) break;
        await new Promise((r) => setTimeout(r, 250));
      }
      return classifyAtDeadline({ pw: !!(last && last.pw) });
    },
    async clear(page) {
      await clearField(page, SEL.password);
    },
  },
  generic: {
    async pick(ctx, siteKey, req = {}) {
      // A dashboard Try names the sign-in page: it gets its own tab, so it never depends on what tab happens to be open.
      if (req.open_url) return await ctx.newPage();
      const open = ctx.pages().filter((p) => /^https?:/i.test(p.url()));
      return open.find((p) => siteKeyFrom(p.url()) === siteKey) ?? open[open.length - 1] ?? null;
    },
    async reach(page, req = {}) {
      if (!req.open_url) return { ready: true };
      try {
        await page.goto(req.open_url, { waitUntil: "domcontentloaded" });
      } catch {
        return { ready: false, why: "timeout" };
      }
      // Sign-in forms often render after load: wait up to 15 s for a password or username field.
      const deadline = Date.now() + 15000;
      while (Date.now() < deadline) {
        if ((await genPw(page).count()) > 0 || (await genUser(page)) !== null) return { ready: true };
        const sh = await shadowRead(page);
        if (sh.pw || sh.user) return { ready: true };
        await page.waitForTimeout(500);
      }
      return { ready: true }; // hasForm() below answers form_not_found with the page as it is
    },
    async hasForm(page) {
      if ((await genPw(page).count()) > 0 || (await genUser(page)) !== null) return true;
      const sh = await shadowRead(page);
      return !!(sh.pw || sh.user);
    },
    async fill(page, username, password, mark) {
      const pwL = genPw(page);
      const userL = await genUser(page);
      if ((await pwL.count()) === 0 && !userL) return shadowFill(page, username, password, mark);
      if ((await pwL.count()) > 0) {
        if (userL) await userL.fill(username);
        await pwL.fill(password);
        mark("filled");
        await genSubmit(page, pwL);
        mark("submitted");
        return {};
      }
      if (!userL) return { abort: "form_not_found" };
      await userL.fill(username);
      mark("filled");
      await genSubmit(page, userL);
      mark("submitted");
      // The password box may sit behind a "Use my password" choice (Microsoft after a rejected passkey): click it once.
      const pwDeadline = Date.now() + Math.min(15000, FILL_TIMEOUT_MS);
      let shown = false;
      let clickedChoice = false;
      for (;;) {
        try {
          if (await pwL.first().isVisible()) {
            shown = true;
            break;
          }
          if (!clickedChoice) {
            const choice = await page.evaluate(() => {
              const vis = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
              const els = Array.prototype.filter.call(document.querySelectorAll("a, button, [role=button], [role=link], div, span"), (el) => {
                return vis(el) && /^use (my|your) password$/i.test((el.innerText || "").trim()) && !el.querySelector("a, button, [role=button]");
              });
              // The innermost match: a wrapper with the same text may not be the element that handles the click.
              const leaf = els.find((el) => !els.some((o) => o !== el && el.contains(o)));
              if (!leaf) return false;
              leaf.click();
              return true;
            });
            if (choice) clickedChoice = true;
          }
        } catch {} // a navigation destroyed the context mid-read: look again
        if (Date.now() >= pwDeadline) break;
        await page.waitForTimeout(250);
      }
      if (!shown) return { abort: "form_not_found", message: "The password field did not appear." };
      await pwL.fill(password);
      await genSubmit(page, pwL);
      return {};
    },
    async observe(page, startPath) {
      // A password box in a closed shadow root is invisible to the light read, and without it a rejected
      // sign-in would read as signed in. The shadow read goes first, and a failed one throws (the caller reads
      // again): if the page navigates between the two reads, the old form is seen by one of them.
      const sh = await withShadow(page, shadowFields);
      const obs = await this.observeLight(page, startPath);
      if (sh.pw) obs.pw = true;
      if (sh.user) obs.user = true;
      return obs;
    },
    async observeLight(page, startPath) {
      return page.evaluate(
        (c) => {
          const shown = (el) => !!el && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
          const vis = (sel) => Array.prototype.filter.call(document.querySelectorAll(sel), shown);
          const err = vis(c.error).find((el) => !/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
          return {
            pw: vis("input[type=password]").length > 0,
            user: vis(c.user).length > 0,
            otp: vis(c.otp).length > 0,
            captcha: vis(c.captcha).length > 0,
            error: err ? (err.innerText || "").trim().slice(0, 200) : "",
            pathChanged: location.pathname !== c.startPath,
            origin: location.origin,
            passkey: new RegExp(c.passkeyRe, "i").test(document.body ? document.body.innerText.slice(0, 4000) : ""),
          };
        },
        {
          passkeyRe: PASSKEY_RE.source,
          error: GENERIC_ERROR_SEL,
          user: [...GENERIC_USER_SELS, "input[type=text]"].join(", "),
          otp: GENERIC_OTP_SEL,
          captcha: GENERIC_CAPTCHA_SEL,
          startPath,
        },
      );
    },
    async clear(page) {
      await clearField(page, "input[type=password]");
      const sh = await shadowRead(page);
      if (!sh.pw) return;
      await withShadow(page, async (cdp) => {
        await cdp.send("DOM.focus", { backendNodeId: sh.pw });
        await page.keyboard.press("Control+A");
        await page.keyboard.press("Delete");
      });
    },
  },
};

const fillReply = (errand_id, state, step, site_message = "", login_id = null) => ({
  status: 200,
  body: { state, step, site_message, login_id, errand_id },
});

async function doFill(req) {
  const { site_key, errand_id, errand_title, requester, for_principal } = req;
  if (busy) {
    logLine("/relay/fill", "browser_busy");
    return fillReply(errand_id, "browser_busy", null);
  }
  busy = true;
  Object.assign(fillRun, { errand_id, step: null, state: null, at: Date.now() });
  const mark = (step) => {
    fillRun.step = step;
    fillRun.at = Date.now();
  };
  const adapterName = FILL_ADAPTERS[site_key];
  const adapter = Object.hasOwn(ADAPTERS, adapterName) ? ADAPTERS[adapterName] : ADAPTERS.generic;
  const isGeneric = adapter === ADAPTERS.generic;
  let step = null;
  let released = false;
  let out;
  try {
    out = await withPage(async (page) => {
      let username = "";
      let password = "";
      let state = null;
      let message = "";
      let failed = true;
      try {
        if (!page) return { state: "form_not_found", message: "Open the sign-in page first.", step: null };
        const reach = await adapter.reach(page, req);
        if (!reach.ready && reach.done) {
          // Answered by the page itself (already signed in, a captcha): no hub call, nothing released, nothing reported.
          failed = false;
          return { state: reach.done.state, message: fillScrub(reach.done.message), step: reach.done.step ?? null };
        }
        if (!reach.ready) {
          return reach.why === "timeout"
            ? { state: "timeout", message: "The site did not answer.", step: null }
            : { state: "form_not_found", message: "No sign-in form on this page.", step: null };
        }
        if (isGeneric && !(await adapter.hasForm(page))) {
          return { state: "form_not_found", message: "No sign-in form on this page.", step: null };
        }
        step = "opened";
        mark(step);
        let origin = "";
        try {
          const u = new URL(page.url());
          if (u.protocol === "http:" || u.protocol === "https:") origin = u.origin;
        } catch {}
        if (!origin) return { state: "wrong_site", message: "The page is not a website.", step };
        if (PASSKEY_SKIP_SITES.includes(site_key)) {
          try {
            const cdpSess = await page.context().newCDPSession(page);
            await cdpSess.send("Page.enable");
            await cdpSess.send("Page.addScriptToEvaluateOnNewDocument", { source: PASSKEY_SKIP_SOURCE });
            await cdpSess.send("Runtime.evaluate", { expression: PASSKEY_SKIP_SOURCE });
          } catch {} // best effort: without it the passkey prompt may hang the tab, and the classifier says so
        }
        const startPath = await page.evaluate(() => location.pathname);
        let reply = await releaseCall({
          url: LOGINS_RELEASE_URL,
          tokenPath: LOGINS_RELEASE_TOKEN_PATH,
          hostHeader: RELEASE_HOST_HEADER,
          body: { site_key, origin, errand_id, errand_title, requester, for_principal },
        });
        if (reply.kind === "hub_unavailable") {
          failed = false;
          return { hub: true, why: reply.why || null };
        }
        if (reply.kind === "state") {
          failed = false;
          const msg =
            reply.state === "paused"
              ? fillScrub("This login is paused: " + (reply.paused_reason || "needs a look") + ".")
              : FILL_MESSAGES[reply.state];
          return { state: reply.state, message: msg, step };
        }
        username = reply.username;
        password = reply.password;
        reply = null; // drop the reply object: the creds now live in the two locals only
        released = true;
        const filled = await adapter.fill(page, username, password, (s) => {
          step = s;
          mark(s);
        });
        let result;
        if (filled.abort) {
          result = { state: filled.abort, message: filled.message || "No sign-in form on this page." };
        } else if (adapter.confirm) {
          result = await adapter.confirm(page);
        } else {
          const deadline = Date.now() + FILL_TIMEOUT_MS;
          let last = null; // the last successful read: a slow site leaves the old form up and reads hang
          let hung = false;
          for (;;) {
            try {
              const read = adapter.observe(page, startPath);
              read.catch(() => {}); // a hung read can settle after the race below
              const obs = await Promise.race([read, new Promise((r) => setTimeout(() => r(null), 750))]);
              if (!obs) hung = true;
              else {
                hung = false;
                last = obs;
                result = classifyAfterSubmit(obs, { origin });
                if (result) break;
              }
            } catch {
              hung = false; // a navigation destroyed the context mid-read: the old form is gone
            }
            if (Date.now() >= deadline) break;
            await new Promise((r) => setTimeout(r, 250));
          }
          if (!result) result = classifyAtDeadline(hung ? { pw: true } : last || { pw: false });
        }
        state = result.state;
        message = fillScrub(result.message, [username, password]);
        if (state === "signed_in") {
          step = "confirmed";
          mark(step);
        }
        failed = false;
        return { state, message, step };
      } finally {
        username = password = "";
        if (failed || (state !== null && state !== "signed_in" && state !== "needs_code")) {
          await adapter.clear(page).catch(() => {});
        }
      }
    }, (ctx) => adapter.pick(ctx, site_key, req));
    if (out.hub) {
      fillRun.state = "hub_unavailable";
      logLine("/relay/fill", "hub_unavailable", { why: out.why || null });
      return { status: 502, body: { error: "hub_unavailable" } };
    }
    let login_id = null;
    if (released) {
      ({ login_id } = await reportCall({
        url: LOGINS_RELEASE_URL,
        tokenPath: LOGINS_RELEASE_TOKEN_PATH,
        hostHeader: RELEASE_HOST_HEADER,
        body: { site_key, for_principal, errand_id, state: out.state, step: out.step, site_message: out.message },
      }));
    }
    fillRun.state = out.state;
    fillRun.step = out.step;
    logLine("/relay/fill", out.state);
    return fillReply(errand_id, out.state, out.step, out.message, login_id);
  } catch (e) {
    fillRun.state = "error";
    logLine("/relay/fill", "error", { err: e && e.name ? String(e.name) : "Error" });
    return { status: 500, body: { error: "The browser step failed" } };
  } finally {
    busy = false;
  }
}

function fillProgress(url) {
  const id = String(new URLSearchParams(url.split("?")[1] || "").get("errand_id") || "").slice(0, 200);
  const live = fillRun.errand_id === id && id !== "" && Date.now() - fillRun.at < FILL_RUN_TTL_MS;
  return { errand_id: id, step: live ? fillRun.step : null, state: live ? fillRun.state : null };
}
// --- fill (END)

// --- http ------------------------------------------------------------------

const nonEmptyStr = (v, max) => typeof v === "string" && v.length > 0 && v.length <= max;

function busyReply(res, route) {
  logLine(route, "busy");
  send(res, 409, { error: "Another step is running", ts: ts() });
}

// Start a step in the background and answer 202 at once; the outcome lands in lastResult
// and the client reads it from GET /relay/status.
function startStep(res, route, fn) {
  busy = true;
  lastResult = null;
  const startedAt = ts();
  send(res, 202, { state: "working", ts: startedAt });
  logLine(route, "accepted");
  (async () => {
    let out;
    try {
      out = await fn();
      logLine(route, out.state);
    } catch (e) {
      // Never log the error object or message: they can carry request data.
      logLine(route, "error", { err: e && e.name ? String(e.name) : "Error" });
      out = { state: "error", message: "The browser step failed", ts: ts() };
    }
    lastResult = { out, at: Date.now() };
    busy = false;
  })();
}

// `storedOnly` (?stored=1): never touch the browser; with no stored result answer {state:"idle"}.
async function statusReply(res, route, storedOnly = false) {
  if (busy) {
    logLine(route, "working");
    return send(res, 200, { state: "working", ts: ts() });
  }
  if (lastResult && Date.now() - lastResult.at < RESULT_TTL_MS && STICKY_STATES.has(lastResult.out.state)) {
    logLine(route, lastResult.out.state);
    return send(res, 200, lastResult.out);
  }
  if (storedOnly) {
    logLine(route, "idle");
    return send(res, 200, { state: "idle", ts: ts() });
  }
  busy = true;
  try {
    const out = await doStatus(); // a live read is not stored: the page itself is the record
    logLine(route, out.state);
    send(res, 200, out);
  } catch (e) {
    logLine(route, "error", { err: e && e.name ? String(e.name) : "Error" });
    send(res, 200, { state: "error", message: "The browser step failed", ts: ts() });
  } finally {
    busy = false;
  }
}

const ROUTES = new Set(["/relay/fill", "/relay/fill/progress", "/relay/code", "/relay/status"]);

const server = http.createServer(async (req, res) => {
  const route = (req.url || "").split("?")[0];
  try {
    // Loopback only, on every route: a request through a proxy, or for another host name, is not found.
    if (!ROUTES.has(route) || isProxied(req.headers, PORT)) {
      logLine(route, "not_found");
      return send(res, 404, { error: "Not found" });
    }
    if (req.method === "GET" && route === "/relay/status") {
      return statusReply(res, route, new URLSearchParams((req.url || "").split("?")[1] || "").get("stored") === "1");
    }
    if (req.method === "POST" && route === "/relay/code") {
      const body = await readJson(req);
      if (typeof body.code !== "string" || !/^\d{4,8}$/.test(body.code)) throw new HttpError(400, "Bad code");
      if (busy) return busyReply(res, route);
      return startStep(res, route, () => doCode(body.code));
    }
    if (req.method === "POST" && route === "/relay/fill") {
      let fillReq;
      const body = await readJson(req);
      try {
        fillReq = validateFillBody(body);
      } catch (e) {
        throw new HttpError(e.code || 400, e.message);
      }
      const out = await doFill(fillReq);
      return send(res, out.status, out.body);
    }
    if (req.method === "GET" && route === "/relay/fill/progress") {
      return send(res, 200, fillProgress(req.url || ""));
    }
    logLine(route, "not_found");
    return send(res, 404, { error: "Not found" });
  } catch (e) {
    const code = e instanceof HttpError ? e.code : 500;
    logLine(route, `rejected_${code}`);
    if (!res.headersSent) send(res, code, { error: e instanceof HttpError ? e.message : "Server error", ts: ts() });
    if (code === 413) res.on("finish", () => req.destroy());
  }
});

server.listen(PORT, HOST);

// Stop cleanly on SIGTERM (systemctl stop/restart) and SIGINT: stop accepting and exit.
// A hung close cannot hold the stop: the timer forces exit after SHUTDOWN_GRACE_MS.
const SHUTDOWN_GRACE_MS = Number(env.SHUTDOWN_GRACE_MS ?? 5000);
let shuttingDown = false;
async function shutdown(signal) {
  if (shuttingDown) return;
  shuttingDown = true;
  logLine("shutdown", signal);
  setTimeout(() => process.exit(0), SHUTDOWN_GRACE_MS).unref();
  server.close();
  server.closeIdleConnections?.();
  process.exit(0);
}
for (const sig of ["SIGTERM", "SIGINT"]) process.on(sig, () => void shutdown(sig));
