import { NextRequest } from "next/server";
import { isString, json, notFound, readObject } from "@/lib/logins/api";
import { isRelayState, recordFillResult } from "@/lib/logins/fill";
import { isOwner, SHARED } from "@/lib/logins/principal";
import { passesReleaseGate } from "@/lib/logins/release";
import { withStore } from "@/lib/logins/store";

export const dynamic = "force-dynamic";

/**
 * POST /api/logins/result: the browser service reports how a fill ended.
 *
 * Gated exactly like /api/logins/release (loopback, not proxied, Host
 * 127.0.0.1:<DASHBOARD_PORT>, the release bearer token); any failure is an
 * empty 404.
 * The body is never logged.
 */
export async function POST(request: NextRequest) {
  if (!passesReleaseGate(request)) return notFound();

  const body = await readObject(request);
  if (!body) return json({ error: "bad-request" }, 400);
  const { site_key, for_principal, errand_id, state, step, site_message } = body;
  const principal = for_principal !== SHARED && isOwner(for_principal) ? for_principal : null;
  if (
    !isString(site_key, 1, 100) ||
    !isString(errand_id, 0, 200) ||
    !isRelayState(state) ||
    !principal ||
    (step !== undefined && !isString(step, 0, 500)) ||
    (site_message !== undefined && !isString(site_message, 0, 2000))
  ) {
    return json({ error: "bad-request" }, 400);
  }

  const login_id = withStore((db) =>
    recordFillResult(db, {
      site_key,
      for_principal: principal,
      errand_id,
      state,
      step: step ?? "",
    })
  );
  return json({ login_id });
}
