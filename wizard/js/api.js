// The setup server's API, and the one place that reads its reply shapes.
export class ApiError extends Error {
  constructor(kind, message, status = 0, body = null) {
    super(message);
    this.kind = kind; // offline | session | refused
    this.status = status;
    this.body = body;
  }
}

const listeners = new Set();
export const onTrouble = (fn) => listeners.add(fn);
const tell = (kind) => listeners.forEach((fn) => fn(kind));

export async function call(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      credentials: "same-origin",
      cache: "no-store",
      headers: method === "POST" ? { "Content-Type": "application/json", "X-Karakos-Setup": "1" } : {},
      body: method === "POST" ? JSON.stringify(body || {}) : undefined,
    });
  } catch {
    tell("offline");
    throw new ApiError("offline", "Setup is not answering. Check that Karakos is still open, then try again.");
  }
  const data = await res.json().catch(() => null);
  if (res.status === 401 || res.status === 403) {
    // A refused sign-in elsewhere carries a message of its own; a lost page session does not have `ok`.
    if (!data || data.ok === undefined) {
      tell("session");
      throw new ApiError("session", "This page is no longer signed in to setup.", res.status, data);
    }
  }
  tell("ok");
  if (!res.ok || (data && data.ok === false)) {
    const said = data && (data.message || (typeof data.error === "string" ? data.error : ""));
    throw new ApiError("refused", said || "That did not work. Try again.", res.status, data);
  }
  return data || {};
}
export const get = (path) => call("GET", path);
export const post = (path, body) => call("POST", path, body);

const isSet = (v) => Boolean(v && typeof v === "object" && v.set);

export async function loadSchema() {
  const raw = await get("/api/schema");
  const list = Array.isArray(raw) ? raw : raw.sections || [];
  return list.map((sec) => ({
    ...sec,
    fields: (sec.fields || []).map((f) => ({
      ...f,
      choices: (f.choices || []).map((c) => (Array.isArray(c) ? { value: c[0], label: c[1] } : c)),
      sublabels: Object.fromEntries((f.sublabels || []).map((s) => (Array.isArray(s) ? [s[0], s[1]] : [s.value, s.label]))),
      show_if: f.show_if && f.show_if.length ? { key: f.show_if[0], values: [].concat(f.show_if[1]) } : null,
    })),
  }));
}

export async function loadAnswers() {
  const raw = await get("/api/answers");
  const flat = raw.answers && typeof raw.answers === "object" ? raw.answers : raw;
  const values = {};
  const saved = new Set();
  for (const [k, v] of Object.entries(flat)) {
    if (v && typeof v === "object") { if (isSet(v)) saved.add(k); } else if (v !== null) values[k] = String(v);
  }
  return { values, saved };
}

// Field errors may come as {key: text}, [{field, message}] or a list of sentences.
export function fieldErrors(body) {
  const src = body && (body.errors || body.field_errors);
  const out = {};
  if (Array.isArray(src)) {
    for (const e of src) {
      if (typeof e === "string") {
        const m = e.match(/'([a-z0-9_]+)'/);
        out[m ? m[1] : "_"] = e.replace(/^'[a-z0-9_]+'[: ]*/, "").replace(/^./, (c) => c.toUpperCase());
      } else out[e.field || e.key || "_"] = e.message || e.error || "Check this value.";
    }
  } else if (src && typeof src === "object") {
    for (const [k, v] of Object.entries(src)) out[k] = Array.isArray(v) ? v[0] : String(v);
  }
  return out;
}

export async function saveAnswers(partial) {
  try {
    return fieldErrors(await post("/api/answers", partial));
  } catch (e) {
    const errs = fieldErrors(e.body);
    if (e.kind === "refused" && Object.keys(errs).length) return errs;
    throw e;
  }
}
