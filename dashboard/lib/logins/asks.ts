/**
 * Login asks in the dashboard. A login ask is a pending ask whose `login` object
 * (bin/login-ask.py) names a site and who it is for. This module decides what a
 * principal may see of one, counts the ones waiting on them, and closes one when
 * a save settles it. Nothing here logs a sign-in URL.
 */

import { ASK_ID_RE, fetchPendingAsks, resolveAsk, type PendingAsk } from "@/lib/asks";
import { principalFor, type Principal } from "@/lib/logins/principal";

export { ASK_ID_RE };

export type AskFor = "me" | "both";

/** What the Save sheet needs from a login ask. No site message. */
export interface LoginAskDetail {
  id: string;
  /** no_login, rejected or locked. */
  kind: string;
  site_key: string;
  site_name: string;
  sign_in_url: string;
  account: string;
  errand_title: string;
  login_id: string;
  for: AskFor;
}

/**
 * What a link to /logins/save/<askId> finds. `resolved` is part of the contract
 * for a reader that lists non-pending asks; this one lists pending ones only, so
 * a closed ask reads `gone`.
 */
export type LoginAskView =
  | { state: "pending"; ask: LoginAskDetail }
  | { state: "other"; name: string; site_name: string }
  | { state: "resolved"; name: string; site_name: string; errand_title: string; at: number; login_id: string }
  | { state: "gone" };

/** An account name as it is shown: first letter upper case. */
export const principalName = (p: string): string => p.charAt(0).toUpperCase() + p.slice(1);

const str = (v: unknown): string => (typeof v === "string" ? v : "");

/** An ask with a login object that is for this principal, or for both. */
export function isForPrincipal(ask: PendingAsk, principal: Principal): boolean {
  const who = ask.login?.for_principal;
  return !!ask.login && (who === principal || who === "both");
}

/** The three request kinds the Logins page lists (D5). Any other login state is not a request. */
export type RequestKind = "no_login" | "rejected" | "locked";

/**
 * One request on the Logins page. Built field by field, so no sign-in page, account or site message
 * can reach a client through it. `created_at` is the ask's own value (seconds or milliseconds).
 */
export interface LoginRequest {
  id: string;
  kind: RequestKind;
  site_name: string;
  errand_title: string;
  created_at: number;
  for: AskFor;
  login_id: string;
}

const REQUEST_KINDS: ReadonlySet<string> = new Set(["no_login", "rejected", "locked"]);

/**
 * The login asks that wait on this principal (isForPrincipal), newest first. Pure. The count the
 * gear and the Settings tile show is always the length of this list.
 */
export function requestsFor(asks: PendingAsk[], principal: Principal): LoginRequest[] {
  return asks
    .filter((a) => isForPrincipal(a, principal) && REQUEST_KINDS.has(str(a.login?.state)))
    .map((a) => ({
      id: a.id,
      kind: str(a.login?.state) as RequestKind,
      site_name: siteNameOf(a),
      errand_title: str(a.login?.errand_title),
      created_at: Number(a.created_at) || 0,
      for: str(a.login?.for_principal) === "both" ? ("both" as const) : ("me" as const),
      login_id: str(a.login?.login_id),
    }))
    .sort((x, y) => epochMs(y.created_at) - epochMs(x.created_at));
}

/** A created_at in seconds or milliseconds, as ageLabel reads it (ops.ts), as milliseconds. */
const epochMs = (v: number): number => (v > 1e12 ? v : v * 1000);

/** How many login asks wait on this principal: one per request. */
export function countNeeding(asks: PendingAsk[], principal: Principal): number {
  return requestsFor(asks, principal).length;
}

function siteNameOf(ask: PendingAsk): string {
  return str(ask.login?.site_name) || str(ask.login?.site_key) || "the site";
}

/** The view of one ask id for one principal. Pure. */
export function viewFor(asks: PendingAsk[], askId: string, principal: Principal): LoginAskView {
  const ask = asks.find((a) => a.id === askId && a.login && typeof a.login === "object");
  if (!ask || !ask.login) return { state: "gone" };
  const who = str(ask.login.for_principal);
  if (who !== principal && who !== "both") {
    return principalFor(who) === who
      ? { state: "other", name: principalName(who), site_name: siteNameOf(ask) }
      : { state: "gone" };
  }
  return {
    state: "pending",
    ask: {
      id: ask.id,
      kind: str(ask.login.state),
      site_key: str(ask.login.site_key),
      site_name: siteNameOf(ask),
      sign_in_url: str(ask.login.sign_in_url),
      account: str(ask.login.account),
      errand_title: str(ask.login.errand_title),
      login_id: str(ask.login.login_id),
      for: who === "both" ? "both" : "me",
    },
  };
}

/**
 * The note the ask records when the dashboard closes it: "<Principal> saved the <Site> login" for
 * a password save, "<Principal> asked to try the <Site> login again" for a retry with no new password.
 */
export const resolveNote = (principal: Principal, siteName: string, action: ResolveAction = "saved"): string =>
  action === "retry"
    ? `${principalName(principal)} asked to try the ${siteName} login again`
    : `${principalName(principal)} saved the ${siteName} login`;

/** What closed the ask: a password save, or a retry of the saved password. */
export type ResolveAction = "saved" | "retry";

export type ResolveOutcome = "resolved" | "skipped" | "failed";

/**
 * A save from /logins/save/<askId> has succeeded: close that ask. The ask must still be
 * pending, carry a login object that is for this principal (or both) and name the site that was
 * saved, so an ask id alone closes nothing else. A failure is logged with fixed words only and
 * never throws: the save has already happened.
 */
export async function resolveForSave(args: {
  principal: Principal;
  askId: string;
  siteKey: string;
  action?: ResolveAction;
}): Promise<ResolveOutcome> {
  try {
    if (!ASK_ID_RE.test(args.askId)) return "skipped";
    const { asks } = await fetchPendingAsks();
    const ask = asks.find((a) => a.id === args.askId);
    if (!ask || !isForPrincipal(ask, args.principal)) return "skipped";
    if (str(ask.login?.site_key) !== args.siteKey) return "skipped";
    const note = resolveNote(args.principal, siteNameOf(ask), args.action ?? "saved");
    if (await resolveAsk(ask.id, note)) return "resolved";
    console.error(`logins: ask ${ask.id} not resolved`);
    return "failed";
  } catch {
    console.error(`logins: ask ${args.askId} not resolved (error)`);
    return "failed";
  }
}
