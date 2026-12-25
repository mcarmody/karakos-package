/**
 * Pure view logic for the website login screens.
 * No React, no fetch, no server imports. Every string a screen shows about a
 * login comes from here, so the rules are tested without a DOM. Nothing here
 * ever sees a password: the client never holds one past the request body.
 */

import { ageLabel, clockLabel, dayKey } from "./time";

/** A dashboard account name, or "shared". */
export type Owner = string;

/** A login as GET /api/logins returns it (LoginView). No password, no notes. */
export interface Login {
  id: string;
  owner: Owner;
  site_key: string;
  label: string;
  login_url: string;
  origin: string;
  extra_origins: string[];
  username: string;
  agent_use: boolean;
  paused: boolean;
  paused_reason: string | null;
  updated_at: number;
  last_event: {
    kind: string;
    state: string | null;
    ts: number;
    principal_or_agent: string;
  } | null;
}

/** An event as the activity and per-login routes return it (EventView). `ts` is unix seconds. */
export interface LoginEvent {
  id: string;
  login_id: string;
  kind: string;
  who: string;
  errand_title: string | null;
  state: string | null;
  step: string | null;
  ts: number;
}

export type Tone = "good" | "bad" | "info" | "plain";

const TLDS = new Set(["com", "org", "net", "edu", "gov", "io", "co", "uk", "app", "info", "us"]);

/**
 * The name a person sees for a login. A label the person chose is kept as
 * typed. When the label is only the site key, the key is shown without its
 * top-level domain, first word capitalised, dashes as spaces.
 */
export function siteName(login: Login): string {
  if (login.label !== login.site_key) return login.label;
  const parts = login.site_key.split("-").filter(Boolean);
  while (parts.length > 1 && TLDS.has(parts[parts.length - 1])) parts.pop();
  if (parts.length === 0) return login.site_key;
  const [first, ...rest] = parts;
  return [first.charAt(0).toUpperCase() + first.slice(1), ...rest].join(" ");
}

/** One or two letters for a tile: the first letter of the first two words. "?" for nothing. */
export function monogram(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "?";
  return words
    .slice(0, 2)
    .map((w) => Array.from(w)[0].toUpperCase())
    .join("");
}

/** A login the house cannot use without the person: rejected or locked. A form fix is the house's job. */
export function needsYou(login: Login): boolean {
  return login.paused && (login.paused_reason === "rejected" || login.paused_reason === "locked");
}

/** The sentence under a row in "Needs you", or the paused status. Empty for anything else. */
export function needsLine(login: Login): string {
  if (!login.paused) return "";
  if (login.paused_reason === "rejected") return `${siteName(login)} rejected the saved password.`;
  if (login.paused_reason === "locked") return `${siteName(login)} locked the account.`;
  if (login.paused_reason === "form_not_found") return "Waiting on a fix";
  return "";
}

/** Needs you first (input order), then the rest by last use, newest first; never used goes after used, ties by name. */
export function groupLogins(logins: Login[]): { needs: Login[]; rest: Login[] } {
  const needs = logins.filter(needsYou);
  const rest = logins
    .filter((l) => !needsYou(l))
    .sort((a, b) => {
      const at = a.last_event?.ts;
      const bt = b.last_event?.ts;
      if (at !== undefined && bt !== undefined && at !== bt) return bt - at;
      if (at !== undefined && bt === undefined) return -1;
      if (at === undefined && bt !== undefined) return 1;
      return siteName(a).localeCompare(siteName(b));
    });
  return { needs, rest };
}

const STATUS_WORDS: Record<string, string> = {
  signed_in: "✓ Signed in",
  released: "Used",
  rejected: "✕ Rejected",
  locked: "✕ Locked",
  needs_code: "Needs a code",
  timeout: "Site did not answer",
  unconfirmed: "Not confirmed",
  form_not_found: "Waiting on a fix",
  wrong_site: "Wrong site, not filled",
  paused: "Paused",
  not_for_agents: "Not for agents",
  rate_limited: "Too many tries this hour",
  browser_busy: "The browser is busy",
  no_login: "No login saved",
};

/** The words for an event or login state. Unknown states read "Used". Null reads "Used" too, from useLine. */
export function statusWords(state: string | null): string {
  if (state === null) return "Used";
  return STATUS_WORDS[state] ?? "Used";
}

/** The colour role for a state. Status is never colour alone: the words always appear with it. */
export function statusTone(state: string | null): Tone {
  if (state === "signed_in") return "good";
  if (state === "rejected" || state === "locked" || state === "wrong_site") return "bad";
  if (state === "needs_code" || state === "unconfirmed" || state === "timeout") return "info";
  return "plain";
}

/** The CSS colour for a tone. Text only: fills use the person's colour elsewhere. */
export function toneColor(tone: Tone): string {
  if (tone === "good") return "var(--good-text)";
  if (tone === "bad") return "var(--bad-text)";
  if (tone === "info") return "var(--info-text)";
  return "var(--ink-2)";
}

const USE_KINDS = new Set(["fill", "try", "release_refused"]);

function capitalise(name: string): string {
  return name.charAt(0).toUpperCase() + name.slice(1);
}

/** "Fri 4:12 PM" or "Today 4:12 PM" in the browser's own time. */
export function whenLabel(ts: number, now: Date): string {
  const then = new Date(ts * 1000);
  const clock = clockLabel(then);
  if (dayKey(then) === dayKey(now)) return `Today ${clock}`;
  const weekday = new Intl.DateTimeFormat("en-US", { weekday: "short" }).format(then);
  return `${weekday} ${clock}`;
}

/** The one line under a login's name: the last real use, or "Not used yet". */
export function useLine(login: Login, now: Date): string {
  const last = login.last_event;
  if (!last || !USE_KINDS.has(last.kind)) return "○ Not used yet";
  return `${whenLabel(last.ts, now)} · ${capitalise(last.principal_or_agent)} · ${statusWords(last.state)}`;
}

const SIGNED_IN_MS = 24 * 60 * 60 * 1000;

/**
 * The state under a saved row (android-whole-app-d5b): "✓ Signed in" when the last result is a success within 24 h,
 * "Used <age>" when there is a last use, else "Never used". `ts` is unix seconds, as the events carry it.
 */
export function savedState(login: Login, now: Date): string {
  const last = login.last_event;
  if (last && last.state === "signed_in" && now.getTime() - last.ts * 1000 <= SIGNED_IN_MS) return "✓ Signed in";
  if (last && USE_KINDS.has(last.kind)) return `Used ${ageLabel(last.ts, now.getTime())}`;
  return "Never used";
}

/** One use. The release writes one `released` fill, and its outcome a second fill that is not another use. */
export const isUse = (e: LoginEvent): boolean => e.kind === "fill" && e.state === "released";

const WEEK_SECONDS = 7 * 86400;

/** Uses in the last seven days. */
export function usesThisWeek(events: LoginEvent[], now: Date): number {
  const cutoff = now.getTime() / 1000 - WEEK_SECONDS;
  return events.filter((e) => isUse(e) && e.ts >= cutoff).length;
}

/** The header line on the list. The uses part is left out when `uses` is null. */
export function header(count: number, uses: number | null): string {
  if (count === 0) return "Nothing saved yet";
  const saved = count === 1 ? "1 saved" : `${count} saved`;
  if (uses === null) return saved;
  const useWord = uses === 1 ? "use" : "uses";
  return `${saved} · ${uses} ${useWord} this week`;
}

/** One sentence per activity event. Fields only, never a value. */
export function eventLine(e: LoginEvent): string {
  const who = capitalise(e.who);
  switch (e.kind) {
    case "create":
      return `Saved by ${who}`;
    case "update": {
      const fields = (e.step ?? "").split(",").map((f) => f.trim()).filter(Boolean);
      if (fields.length === 0) return `Changed by ${who}`;
      if (fields.includes("password")) return `Changed by ${who}: password replaced`;
      return `Changed by ${who}: ${fields.map((f) => f.replace(/_/g, " ")).join(", ")}`;
    }
    case "owner_change":
      return `Owner changed by ${who}`;
    case "fill": {
      const title = e.errand_title ? ` for ${e.errand_title}` : "";
      if (!e.state || e.state === "released") return `${who} used it${title}`;
      const verb = e.state === "signed_in" ? "signed in" : "tried to sign in";
      return `${who} ${verb}${title} · ${statusWords(e.state)}`;
    }
    case "release_refused":
      return e.state ? `${who} was refused: ${statusWords(e.state)}` : `${who} was refused`;
    case "try":
      return `${who} tried it`;
    case "show":
      return `Shown to ${who}`;
    case "delete":
      return `Deleted by ${who}`;
    default:
      return "Activity";
  }
}

/** The delete sheet's line about what stops, with the month's use count. */
export function deleteConsequence(name: string, fills30: number, capped: boolean): string {
  const stop = `Errands that need ${name} will stop and ask you.`;
  if (fills30 === 0) return `${stop} Not used this month.`;
  if (capped) return `${stop} Used ${fills30}+ times this month.`;
  if (fills30 === 1) return `${stop} Used once this month.`;
  return `${stop} Used ${fills30} times this month.`;
}

/** The word for a login shared by every account: "Both" for two accounts, "Everyone" for more. */
export const sharedLabel = (accounts: string[]): string => (accounts.length > 2 ? "Everyone" : "Both");

/** How an owner reads on screen. */
export const ownerLabel = (owner: Owner, accounts: string[]): string =>
  owner === "shared" ? sharedLabel(accounts) : capitalise(owner);

const OWNER_COLOURS = ["var(--owner-a)", "var(--owner-b)"];

/** The colour bar of an owner: one per account in turn, and one for shared. */
export function ownerColour(owner: Owner, accounts: string[]): string {
  const i = accounts.indexOf(owner);
  return i === -1 ? "var(--owner-shared)" : OWNER_COLOURS[i % OWNER_COLOURS.length];
}

/** The warning before a shared login becomes Just me: the other accounts' errands lose it. Null otherwise. */
export function ownerChangeWarning(from: string, to: string, me: string, accounts: string[]): string | null {
  if (from !== "shared" || to !== me) return null;
  const others = accounts.filter((a) => a !== me);
  if (others.length === 0) return null;
  const whose = others.length === 1 ? `${capitalise(others[0])}'s` : "Other people's";
  return `${whose} errands will stop using this login.`;
}

/** Host slug and origin from a sign-in page address. Same rule as siteKeyFrom on the server. Null for anything not http(s). */
export function siteFromUrl(url: string): { siteKey: string; origin: string } | null {
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    return null;
  }
  if (u.protocol !== "https:" && u.protocol !== "http:") return null;
  const host = u.hostname.toLowerCase().replace(/^www\./, "");
  const siteKey = host.replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  if (!siteKey) return null;
  return { siteKey, origin: u.origin };
}

export interface SaveForm {
  for: "me" | "both";
  url: string;
  username: string;
  password: string;
  me: string;
}

/** The POST body for a new login. `owner` is the caller or shared, never another account. */
export function saveBody(form: SaveForm): Record<string, unknown> {
  return {
    owner: form.for === "both" ? "shared" : form.me,
    login_url: form.url,
    username: form.username,
    password: form.password,
  };
}

/** A Try that has not ended after this many seconds ends on this side as "didn't answer". */
export const TRY_GIVE_UP_SECONDS = 45;

/** How far the browser has got, from the service's step text: 0 nothing yet, 1 opened, 2 filled, 3 waiting. */
export function stepLevel(step: string | null | undefined): 0 | 1 | 2 | 3 {
  const s = (step ?? "").toLowerCase();
  if (/wait|submit|sent|confirm/.test(s)) return 3;
  if (/fill|typed|enter|password|username/.test(s)) return 2;
  if (/open|load|navigat|page/.test(s)) return 1;
  return 0;
}

/** The progress lines of a running Try: done steps with a tick, the current one with a clock. */
export function tryStepLines(step: string | null | undefined, name: string): string[] {
  const active = Math.min(stepLevel(step), 2);
  const done = ["✓ Opened the page", "✓ Filled", `✓ Waiting for ${name}`];
  const now = ["◔ Opening the page", "◔ Filling in", `◔ Waiting for ${name}`];
  return [...done.slice(0, active), now[active]];
}

/** The one sentence a finished Try ends with. Never "Sign-in failed". */
export function tryResultLine(state: string, name: string): string {
  switch (state) {
    case "signed_in":
      return "✓ Signed in. Saved.";
    case "rejected":
      return `✕ ${name} rejected the saved password.`;
    case "locked":
      return `✕ ${name} locked the account.`;
    case "timeout":
      return `${name} didn't answer`;
    default:
      return statusWords(state);
  }
}

/** Seconds as a whole count for the elapsed readout. */
export function elapsedLabel(ms: number): string {
  return `${Math.max(0, Math.floor(ms / 1000))} s`;
}

/** What a link to /logins/save/<askId> found. Mirrors lib/logins/asks.ts LoginAskView. */
export type AskLanding =
  | {
      state: "pending";
      ask: {
        id: string;
        kind: string;
        site_key: string;
        site_name: string;
        sign_in_url: string;
        account: string;
        errand_title: string;
        login_id: string;
        for: "me" | "both";
      };
    }
  | { state: "other"; name: string; site_name: string }
  | { state: "resolved"; name: string; site_name: string; errand_title: string; at: number; login_id: string }
  | { state: "gone" };

export interface LateCopy {
  /** The mark and the sentence, as one heading. */
  title: string;
  line: string | null;
  /** Which button, if any. */
  button: "open" | "anyway" | null;
}

const clock = (ts: number): string =>
  new Date(ts * 1000).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });

/**
 * The saved login a pending ask is about, when its sign-in was rejected or locked: that page has the retry
 * and carries the ask. Null means the Save sheet opens (no saved login yet, or a link that found nothing).
 */
export function retryTarget(landing: AskLanding): { loginId: string; askId: string } | null {
  if (landing.state !== "pending") return null;
  const { kind, login_id: loginId, id: askId } = landing.ask;
  return (kind === "rejected" || kind === "locked") && loginId ? { loginId, askId } : null;
}

/** The copy of each late-link state. Never an error page. */
export function lateCopy(landing: Exclude<AskLanding, { state: "pending" }>): LateCopy {
  switch (landing.state) {
    case "resolved": {
      const task = landing.errand_title ? ` The agent is back on ${landing.errand_title}.` : "";
      return {
        title: `✓ ${landing.name} saved it.`,
        line: `${landing.name} saved the ${landing.site_name} login at ${clock(landing.at)}.${task}`,
        button: "open",
      };
    }
    case "other":
      return {
        title: `○ This one is ${landing.name}'s.`,
        line: `An agent asked ${landing.name} for it. Nothing for you to do.`,
        button: null,
      };
    default:
      return { title: "○ Nothing is waiting", line: "You can still save it for next time.", button: "anyway" };
  }
}

/** The line a successful Save and try it ends with, for a save that came from an ask. */
export function savedLine(errandTitle: string): string {
  return errandTitle ? `✓ Signed in. Saved. The agent is back on ${errandTitle}.` : "✓ Signed in. Saved.";
}

// ---- Requests: the login asks that wait on the person, listed above the saved logins. ----

/** One request as GET /api/logins/asks?list=1 returns it (lib/logins/asks.ts LoginRequest). Never a sign-in page or account. */
export interface LoginRequest {
  id: string;
  kind: "no_login" | "rejected" | "locked";
  site_name: string;
  errand_title: string;
  created_at: number;
  for: "me" | "both";
  login_id: string;
}

/** What a request row shows. Pure, so the rules are tested without a DOM. */
export interface RequestRowView {
  title: string;
  sub: string;
  /** Tap: the page that holds the request's first step. */
  href: string;
  /** The "Both" chip after the title. */
  both: boolean;
}

/** The page a request opens: the Save sheet for a first password, else the login's own page. A request with no login row goes to the Save sheet. */
export function requestHref(r: LoginRequest): string {
  if (r.kind === "no_login" || !r.login_id) return `/logins/save/${r.id}`;
  return `/logins/${r.login_id}`;
}

export function requestRowView(r: LoginRequest, now: Date): RequestRowView {
  const title =
    r.kind === "no_login"
      ? `${r.site_name} needs a password`
      : r.kind === "rejected"
        ? `${r.site_name} rejected the password`
        : `${r.site_name} locked the account`;
  return {
    title,
    sub: `${r.errand_title} · ${ageLabel(r.created_at, now.getTime())}`,
    href: requestHref(r),
    both: r.for === "both",
  };
}

/** "1 needs you", "N need you", or "Nothing needs you", then "M saved". The count is the requests on the page. */
export function loginsSubline(needing: number, saved: number): string {
  const need = needing === 0 ? "Nothing needs you" : needing === 1 ? "1 needs you" : `${needing} need you`;
  return `${need} · ${saved} saved`;
}

/** The hint under the requests. */
export const REQUEST_HINT = "Tap to open.";

/** Paused logins that have an open request are listed under the request, not again under "Needs you". */
export function unrequestedNeeds(needs: Login[], requests: LoginRequest[] | null): Login[] {
  if (!requests) return needs;
  const ids = new Set(requests.map((r) => r.login_id).filter((id) => id !== ""));
  return needs.filter((l) => !ids.has(l.id));
}
