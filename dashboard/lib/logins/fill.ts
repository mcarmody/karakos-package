/**
 * Fill results and Try runs. The browser service (LOGINS_BROWSER_URL, default
 * loopback port 3030) reports each fill to POST /api/logins/result; a Try on
 * the dashboard starts a run, calls the service without waiting, and keeps the outcome in memory for ten minutes. Nothing
 * here logs, and no password ever passes through this module.
 */

import * as crypto from "crypto";
import type Database from "better-sqlite3";
import { findRowFor } from "@/lib/logins/release";
import { addEvent } from "@/lib/logins/store";
import type { Principal } from "@/lib/logins/principal";

/** The closed set of fill states the relay may report. */
export const RELAY_STATES = [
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
] as const;
export type RelayState = (typeof RELAY_STATES)[number];

export const isRelayState = (v: unknown): v is RelayState =>
  typeof v === "string" && (RELAY_STATES as readonly string[]).includes(v);

/** States that pause the login until the person fixes or confirms it. */
const PAUSING_STATES: ReadonlySet<string> = new Set(["rejected", "locked", "form_not_found"]);

export interface FillResult {
  site_key: string;
  for_principal: Principal;
  errand_id: string;
  state: RelayState;
  step: string;
}

/**
 * Write one `fill` event for a relay result and pause on rejected, locked and
 * form_not_found. The errand title and requester are the ones the release wrote
 * for this errand (the requester is "agent" when there is none).
 * Returns the login id, or null when no row matches.
 */
export function recordFillResult(db: Database.Database, r: FillResult): string | null {
  const row = findRowFor(db, r.site_key, r.for_principal);
  if (!row) return null;
  db.transaction(() => {
    let title = "";
    let who = "agent";
    if (r.errand_id) {
      const prior = db
        .prepare(
          `SELECT errand_title, principal_or_agent FROM login_events
           WHERE login_id = ? AND kind = 'fill' AND errand_id = ?
           ORDER BY rowid DESC LIMIT 1`
        )
        .get(row.id, r.errand_id) as
        | { errand_title: string | null; principal_or_agent: string }
        | undefined;
      title = prior?.errand_title ?? "";
      who = prior?.principal_or_agent ?? who;
    }
    addEvent(db, {
      login_id: row.id,
      kind: "fill",
      principal_or_agent: who,
      errand_title: title,
      errand_id: r.errand_id,
      state: r.state,
      step: r.step,
    });
    if (PAUSING_STATES.has(r.state)) {
      db.prepare("UPDATE logins SET paused = 1, paused_reason = ? WHERE id = ?").run(r.state, row.id);
    }
  })();
  return row.id;
}

// ---- Try runs ----------------------------------------------------------------

export const RUN_TTL_MS = 10 * 60 * 1000;
export const TRY_TITLE = "Try the saved login";
const RELAY_CALL_MS = 120_000;
const PROGRESS_MS = 3_000;

export interface TryRun {
  loginId: string;
  principal: Principal;
  state: string | null;
  step: string;
  site_message: string;
  done: boolean;
  at: number;
}

const runs = new Map<string, TryRun>();

export const relayUrl = (): string =>
  (process.env.LOGINS_BROWSER_URL || "http://127.0.0.1:3030").replace(/\/+$/, "");

export const RUN_RE = /^[0-9a-f]{16}$/;

function sweep(now: number) {
  for (const [k, v] of runs) if (now - v.at > RUN_TTL_MS) runs.delete(k);
}

export function getRun(run: string, loginId: string, principal: Principal): TryRun | null {
  sweep(Date.now());
  const r = runs.get(run);
  return r && r.loginId === loginId && r.principal === principal ? r : null;
}

export function clearRunsForTests(): void {
  runs.clear();
}

const str = (v: unknown, max: number): string => (typeof v === "string" ? v.slice(0, max) : "");

const TIMEOUT_MESSAGE = "The browser did not answer.";
const PROBE_ID = "availability-probe";
const PROBE_MS = 1_500;

/** True only when the browser service answers its progress route. Until then Try is hidden. */
export async function browserAvailable(): Promise<boolean> {
  try {
    const res = await fetch(`${relayUrl()}/relay/fill/progress?errand_id=${PROBE_ID}`, {
      signal: AbortSignal.timeout(PROBE_MS),
    });
    if (!res.ok) return false;
    const body: unknown = await res.json();
    return !!body && typeof body === "object" && (body as Record<string, unknown>).errand_id === PROBE_ID;
  } catch {
    return false;
  }
}

/** Start a run and call the relay in the background. Returns the run id at once. */
export function startTry(
  loginId: string,
  siteKey: string,
  principal: Principal,
  loginUrl?: string
): string {
  const now = Date.now();
  sweep(now);
  const run = crypto.randomBytes(8).toString("hex");
  const entry: TryRun = { loginId, principal, state: null, step: "", site_message: "", done: false, at: now };
  runs.set(run, entry);

  const finish = (state: string, step: string, site_message: string) => {
    entry.state = state;
    entry.step = step;
    entry.site_message = site_message;
    entry.done = true;
    entry.at = Date.now();
  };

  void (async () => {
    try {
      const res = await fetch(`${relayUrl()}/relay/fill`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          site_key: siteKey,
          errand_id: `try-${run}`,
          errand_title: TRY_TITLE,
          requester: principal,
          for_principal: principal,
          // The relay opens the saved sign-in page in its own tab, so a Try never depends on which tab is open.
          ...(loginUrl ? { open_url: loginUrl } : {}),
        }),
        signal: AbortSignal.timeout(RELAY_CALL_MS),
      });
      if (!res.ok) return finish("timeout", entry.step, TIMEOUT_MESSAGE);
      const body: unknown = await res.json().catch(() => null);
      const o = body && typeof body === "object" ? (body as Record<string, unknown>) : null;
      if (!o || !isRelayState(o.state)) return finish("timeout", entry.step, TIMEOUT_MESSAGE);
      finish(o.state, str(o.step, 500) || entry.step, str(o.site_message, 1000));
    } catch {
      finish("timeout", entry.step, TIMEOUT_MESSAGE);
    }
  })();
  return run;
}

/** While the call is pending, ask the relay how far it has got. Failures change nothing. */
export async function refreshProgress(run: string, entry: TryRun): Promise<void> {
  if (entry.done) return;
  try {
    const res = await fetch(
      `${relayUrl()}/relay/fill/progress?errand_id=${encodeURIComponent(`try-${run}`)}`,
      { signal: AbortSignal.timeout(PROGRESS_MS) }
    );
    if (!res.ok) return;
    const body: unknown = await res.json().catch(() => null);
    const step = body && typeof body === "object" ? (body as Record<string, unknown>).step : null;
    if (!entry.done && typeof step === "string") entry.step = step.slice(0, 500);
  } catch {
    /* the relay may be busy; the poll tries again */
  }
}
