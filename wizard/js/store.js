import { loadAnswers, loadSchema, saveAnswers } from "./api.js";

// What the page knows. Secret values are never kept: only that one is saved.
export const store = {
  schema: [], values: {}, saved: new Set(), errors: {}, checks: {}, visited: new Set(), install: "",
  names: {}, // Discord ID -> the name people know it by
};
const subs = new Set();
export const subscribe = (fn) => { subs.add(fn); return () => subs.delete(fn); };
export const changed = () => subs.forEach((fn) => fn());

const KEEP = "karakos-setup-view"; // progress marks only, no answers
function remember() {
  try {
    sessionStorage.setItem(KEEP, JSON.stringify({
      checks: store.checks, visited: [...store.visited], install: store.install, names: store.names,
    }));
  } catch { /* private window: marks last until reload */ }
}

export async function load() {
  store.schema = await loadSchema();
  await refresh();
  try {
    const k = JSON.parse(sessionStorage.getItem(KEEP) || "{}");
    store.checks = k.checks || {};
    store.visited = new Set(k.visited || []);
    store.install = k.install || "";
    store.names = k.names || {};
  } catch { /* start fresh */ }
}
export async function refresh() {
  const a = await loadAnswers();
  store.values = a.values;
  store.saved = a.saved;
}

export const fieldOf = (key) => {
  for (const sec of store.schema) for (const f of sec.fields) if (f.key === key) return f;
  return null;
};
export const isSecret = (f) => f.type === "secret" || Boolean(f.secret) || f.key === "calendar_links";
export const has = (key) => store.saved.has(key) || Boolean(store.values[key]);
export const valueOf = (key) => {
  const v = store.values[key];
  if (v !== undefined && v !== "") return v;
  const f = fieldOf(key);
  return (f && f.default) || "";
};
export const visible = (f, read = valueOf) => !f.show_if || f.show_if.values.includes(read(f.show_if.key));

export function setCheck(name, result) { store.checks[name] = result; remember(); changed(); }
export function nameIds(map) { Object.assign(store.names, map); remember(); }
export function visit(id) { store.visited.add(id); remember(); }
export function setInstall(v) { store.install = v; remember(); changed(); }

let queue = Promise.resolve();
// Saves run one after another. Resolves to the errors the server returned.
export function save(partial) {
  const run = queue.then(async () => {
    if (!Object.keys(partial).length) return {};
    const errs = await saveAnswers(partial);
    for (const [k, v] of Object.entries(partial)) {
      delete store.errors[k];
      if (errs[k]) continue;
      const f = fieldOf(k);
      const sec = store.schema.find((x) => x.fields.includes(f));
      if (sec && sec.check && (store.values[k] || "") !== v) delete store.checks[sec.check];
      if (f && isSecret(f)) { if (v) store.saved.add(k); else store.saved.delete(k); } else store.values[k] = v;
    }
    Object.assign(store.errors, errs);
    remember();
    changed();
    return errs;
  });
  queue = run.catch(() => {});
  return run;
}

// The rules that join fields. The server has the last word; these let the page
// name a missing value next to its field before anything is sent.
const NEEDS = [
  [["mail_provider", ["gmail", "icloud", "fastmail", "yahoo", "other"]], ["mail_address", "mail_password"]],
  [["mail_provider", ["other"]], ["mail_imap_host", "mail_smtp_host"]],
  [["calendar_mode", ["link"]], ["calendar_links"]],
  [["calendar_mode", ["google"]], ["google_client_id", "google_client_secret", "google_refresh_token"]],
  [["calendar_mode", ["caldav"]], ["caldav_url", "caldav_user", "caldav_password"]],
];
export function missing(sec) {
  const out = [];
  const keys = new Set(sec.fields.map((f) => f.key));
  for (const f of sec.fields) if (f.required && visible(f) && !has(f.key) && !f.default) out.push(f.key);
  for (const [[key, vals], need] of NEEDS) {
    if (keys.has(key) && vals.includes(valueOf(key))) out.push(...need.filter((k) => keys.has(k) && !has(k)));
  }
  if (keys.has("ha_url") && has("ha_url") !== has("ha_token")) out.push(has("ha_url") ? "ha_token" : "ha_url");
  if (sec.id === "claude" && !has("claude_oauth_token")) out.push("claude_oauth_token"); // setup.sh cannot sign in for you
  return [...new Set(out)];
}

// off: an optional section left alone. The state shown in the rail and on Review.
export function stateOf(sec) {
  const gate = { mail: "mail_provider", calendar: "calendar_mode" }[sec.id];
  const used = gate
    ? valueOf(gate) !== "none"
    : sec.fields.some((f) => store.saved.has(f.key) || (store.values[f.key] || "") !== "" && store.values[f.key] !== (f.default || ""));
  if (sec.fields.some((f) => store.errors[f.key] && visible(f))) return "fix";
  if (sec.optional && !used) return "off";
  if (missing(sec).length) return used || store.visited.has(sec.id) ? "fix" : "todo";
  if (!sec.optional && !used && !store.visited.has(sec.id)) return "todo";
  if (sec.check && store.checks[sec.check] && !store.checks[sec.check].ok) return "fix";
  if (sec.check && !store.checks[sec.check]) return "untested";
  return "done";
}
export const STATE_TEXT = { off: "Not set", fix: "Needs a look", todo: "To do", untested: "Not tested", done: "Ready" };
export const optionalState = (sec) => {
  const st = stateOf(sec);
  if (sec.id === "limits") {
    const day = Number(valueOf("cost_daily_limit") || 25);
    const month = Number(valueOf("cost_monthly_limit") || 500);
    if (day > 0 && month > 0) return `$${day % 1 ? day.toFixed(2) : day} a day, $${month % 1 ? month.toFixed(2) : month} a month`;
  }
  if (sec.check) return { done: "Connected", off: "Not connected" }[st] || STATE_TEXT[st];
  return { done: "Changed", off: "Standard" }[st] || STATE_TEXT[st];
};
