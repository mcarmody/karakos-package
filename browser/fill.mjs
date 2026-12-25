// Saved-login fill: the pure parts (validation, classification, the dashboard release call).
// Stdlib only, no Playwright. Secrets rule: nothing here logs, and no error carries the token or a password.
import fs from "node:fs";
import http from "node:http";
import { URL } from "node:url";

export const FILL_STATES = [
  "signed_in",
  "rejected",
  "locked",
  "needs_code",
  "timeout",
  "form_not_found",
  "unconfirmed",
  "no_login",
  "wrong_site",
  "paused",
  "not_for_agents",
  "browser_busy",
  "rate_limited",
];
export const FILL_STEPS = ["opened", "filled", "submitted", "confirmed"];

// Shaped like server.mjs's HttpError ({code, message}) without importing it.
class BodyError extends Error {
  constructor(field) {
    super(`Bad request: ${field}`);
    this.name = "HttpError";
    this.code = 400;
  }
}

const SITE_KEY_RE = /^[a-z0-9][a-z0-9-]{0,62}$/;
const PRINCIPAL_RE = /^[^\u0000-\u001f\u007f]{1,64}$/;
const strLen = (v, max) => typeof v === "string" && v.length >= 1 && v.length <= max;

export function validateFillBody(body) {
  const b = body && typeof body === "object" ? body : {};
  if (typeof b.site_key !== "string" || !SITE_KEY_RE.test(b.site_key)) throw new BodyError("site_key");
  if (!strLen(b.errand_id, 200)) throw new BodyError("errand_id");
  if (!strLen(b.errand_title, 500)) throw new BodyError("errand_title");
  if (!strLen(b.requester, 200)) throw new BodyError("requester");
  // A dashboard account name; the dashboard decides whether it is one of its accounts.
  if (typeof b.for_principal !== "string" || !PRINCIPAL_RE.test(b.for_principal)) throw new BodyError("for_principal");
  const out = {
    site_key: b.site_key,
    errand_id: b.errand_id,
    errand_title: b.errand_title,
    requester: b.requester,
    for_principal: b.for_principal,
  };
  // open_url: sent only by the dashboard's Try (the login's saved sign-in page). The generic adapter opens it in a new tab;
  // an errand never sends it, so an errand still fills the tab the agent already has open.
  if (b.open_url !== undefined) {
    if (!strLen(b.open_url, 2048)) throw new BodyError("open_url");
    let u;
    try {
      u = new URL(b.open_url);
    } catch {
      throw new BodyError("open_url");
    }
    if (u.protocol !== "https:" && u.protocol !== "http:") throw new BodyError("open_url");
    out.open_url = u.href;
  }
  return out;
}

const FORWARD_HEADERS = ["x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "x-real-ip", "forwarded"];

// True for anything that came through a reverse proxy: forwarding headers, or a Host that is not loopback.
export function isProxied(headers, port) {
  const h = headers || {};
  if (FORWARD_HEADERS.some((k) => h[k] !== undefined)) return true;
  const host = h.host;
  return !(host === `127.0.0.1:${port}` || host === `localhost:${port}`);
}

// Cleans a site-supplied message before it leaves the process: control characters out, secrets hidden, 140 max.
export function scrub(text, secrets = []) {
  if (typeof text !== "string") return "";
  let s = text.replace(/[\u0000-\u001f\u007f-\u009f]/g, " ").replace(/\s+/g, " ");
  // Longest first: one secret can contain another (a password inside a username).
  const list = secrets.filter((x) => typeof x === "string" && x.length >= 4).sort((a, b) => b.length - a.length);
  for (const secret of list) {
    const esc = secret.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    s = s.replace(new RegExp(esc, "gi"), "[hidden]");
  }
  return s.trim().slice(0, 140);
}

const REFUSALS = new Set(["no_login", "wrong_site", "not_for_agents", "rate_limited", "paused"]);

export function mapReleaseReply(status, body) {
  if (status === 200 && body && typeof body === "object") {
    if (typeof body.username === "string" && typeof body.password === "string") {
      return { kind: "creds", username: body.username, password: body.password };
    }
    if (typeof body.state === "string" && REFUSALS.has(body.state)) {
      if (body.state === "paused") {
        return {
          kind: "state",
          state: "paused",
          paused_reason: typeof body.paused_reason === "string" ? body.paused_reason : null,
        };
      }
      return { kind: "state", state: body.state };
    }
  }
  return { kind: "hub_unavailable" };
}

export const LOCKED_RE = /locked|too many|try again later|temporar|verify you are human|captcha|suspend|disabled/i;

// Microsoft sign-in opens a WebAuthn passkey prompt Steel cannot answer. Making navigator.credentials.get reject at
// once makes the site offer "Use my password". Injected (CDP) before the login is released, for PASSKEY_SKIP_SITES.
export const PASSKEY_SKIP_SOURCE = `(() => { try { const c = navigator.credentials; if (!c) return;
  const rej = () => Promise.reject(new DOMException("The operation either timed out or was not allowed.", "NotAllowedError"));
  c.get = function (o) { if (o && o.publicKey) return rej(); return Promise.resolve(null); };
} catch (e) {} })();`;
export const PASSKEY_SKIP_DEFAULT_JSON = '["login-microsoftonline-com"]';
export const PASSKEY_RE = /passkey|security key|face, fingerprint, PIN|Windows Hello/i;

// `start.origin` is the origin the login was released for. A different origin with a form or error on it is a
// hand-off to another site (SSO), not a verdict on this login.
export function classifyAfterSubmit(obs, start = {}) {
  const o = obs || {};
  const s = start || {};
  if (o.captcha) return { state: "locked", message: "The site asked for a captcha." };
  if (o.origin && s.origin && o.origin !== s.origin && (o.pw || o.user || o.error)) {
    let host = o.origin;
    try {
      host = new URL(o.origin).host;
    } catch {}
    return { state: "unconfirmed", message: "Sign-in moved to " + host + "." };
  }
  if (!o.pw && o.passkey) return { state: "unconfirmed", message: "The site asked for a passkey." };
  if (o.pw && typeof o.error === "string" && LOCKED_RE.test(o.error)) return { state: "locked", message: o.error };
  if (o.pw && o.error) return { state: "rejected", message: o.error };
  if (!o.pw && o.otp) return { state: "needs_code", message: "The site sent a code." };
  if (!o.pw && (!o.user || o.pathChanged)) return { state: "signed_in", message: "" };
  return null;
}

export function classifyAtDeadline(obs) {
  if (obs && obs.pw) return { state: "timeout", message: "The site did not answer." };
  return { state: "unconfirmed", message: "Submitted, but could not tell if it signed in." };
}

const MAX_REPLY = 64 * 1024;

function readToken(tokenPath) {
  try {
    return fs.readFileSync(tokenPath, "utf8").trim();
  } catch {
    return "";
  }
}

// POST JSON with node:http so the Host header is honoured. Resolves {status, json}; null on any failure.
function postJson({ url, route, token, body, hostHeader, timeoutMs }) {
  return new Promise((resolve) => {
    let settled = false;
    const done = (v) => {
      if (!settled) {
        settled = true;
        resolve(v);
      }
    };
    let req;
    try {
      const u = new URL(route, url);
      const data = Buffer.from(JSON.stringify(body));
      req = http.request(
        {
          method: "POST",
          hostname: u.hostname,
          port: u.port || 80,
          path: u.pathname,
          headers: {
            Host: hostHeader,
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
            "Content-Length": data.length,
          },
          timeout: timeoutMs,
        },
        (res) => {
          const chunks = [];
          let size = 0;
          res.on("data", (c) => {
            size += c.length;
            if (size > MAX_REPLY) {
              res.destroy();
              return done(null);
            }
            chunks.push(c);
          });
          res.on("end", () => {
            let json = null;
            try {
              json = JSON.parse(Buffer.concat(chunks).toString("utf8"));
            } catch {}
            done({ status: res.statusCode, json });
          });
          res.on("error", () => done(null));
        },
      );
      req.on("timeout", () => {
        req.destroy();
        done(null);
      });
      req.on("error", () => done(null));
      req.end(data);
    } catch {
      try {
        req?.destroy();
      } catch {}
      done(null);
    }
  });
}

export async function releaseCall({ url, tokenPath, body, hostHeader = "127.0.0.1:3000", timeoutMs = 10000 }) {
  const token = readToken(tokenPath);
  if (!token) return { kind: "hub_unavailable", why: "no_token" };
  const r = await postJson({ url, route: "/api/logins/release", token, body, hostHeader, timeoutMs });
  if (!r) return { kind: "hub_unavailable", why: "no_answer" };
  if (r.json === null) return { kind: "hub_unavailable", why: `http_${r.status}_no_json` };
  const m = mapReleaseReply(r.status, r.json);
  // Why the dashboard refused, for the log only: the status and an error word, never the body's other fields.
  if (m.kind === "hub_unavailable") m.why = `http_${r.status}${typeof r.json.error === "string" ? "_" + r.json.error.slice(0, 40) : ""}`;
  return m;
}

export async function reportCall({ url, tokenPath, body, hostHeader = "127.0.0.1:3000", timeoutMs = 3000 }) {
  try {
    const token = readToken(tokenPath);
    if (!token) return { login_id: null };
    const r = await postJson({ url, route: "/api/logins/result", token, body, hostHeader, timeoutMs });
    if (r && r.status === 200 && r.json && typeof r.json.login_id === "string") return { login_id: r.json.login_id };
  } catch {}
  return { login_id: null };
}

export function siteKeyFrom(url) {
  try {
    const u = new URL(url);
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    const host = u.hostname.toLowerCase().replace(/^www\./, "");
    if (!host) return null;
    const key = host.replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
    return key || null;
  } catch {
    return null;
  }
}

// The default site-to-adapter map (server.mjs parses it). Every site not named here uses `generic`.
export const FILL_ADAPTERS_DEFAULT_JSON = '{"amazon-com":"amazon"}';

// Amazon's classified page (classifyRaw in server.mjs) mapped into the closed set. null: not readable yet.
export function classifyAmazon(c) {
  const r = c || {};
  if (r.state === "needs_captcha") return { state: "locked", message: "Amazon asked for a captcha." };
  if (r.state === "error") {
    const message = typeof r.message === "string" ? r.message : "";
    return LOCKED_RE.test(message) ? { state: "locked", message } : { state: "rejected", message };
  }
  if (r.state === "needs_code") return { state: "needs_code", message: "Amazon sent a sign-in code." };
  if (r.state === "needs_approval") {
    return { state: "needs_code", message: "Amazon wants approval in its app, or a code." };
  }
  if (r.state === "signed_in") return { state: "signed_in", message: "" };
  return null;
}
