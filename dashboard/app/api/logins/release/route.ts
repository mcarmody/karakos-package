import { NextRequest } from "next/server";
import { isString, json, notFound, readObject } from "@/lib/logins/api";
import {
  decideRelease,
  passesReleaseGate,
  type ReleaseRequest,
} from "@/lib/logins/release";
import { isOwner, SHARED } from "@/lib/logins/principal";
import { withStore } from "@/lib/logins/store";

export const dynamic = "force-dynamic";

/**
 * POST /api/logins/release: hand one login to an agent, once the checks pass.
 *
 * Loopback only: a request that came through a proxy or from another host, or
 * whose Host is not 127.0.0.1:<DASHBOARD_PORT>, gets an empty 404, as does a
 * missing or wrong bearer token.
 * Middleware lets this path through without a session (the token is the
 * credential), so these checks are the whole gate.
 */
export async function POST(request: NextRequest) {
  if (!passesReleaseGate(request)) return notFound();

  const body = await readObject(request);
  if (!body) return json({ error: "bad-request" }, 400);
  const { site_key, origin, errand_id, errand_title, requester, for_principal } = body;
  const principal = for_principal !== SHARED && isOwner(for_principal) ? for_principal : null;
  if (
    !isString(site_key, 1, 100) ||
    !isString(origin, 1, 2000) ||
    !isString(errand_id, 0, 200) ||
    !isString(errand_title, 0, 500) ||
    !isString(requester, 1, 200) ||
    !principal
  ) {
    return json({ error: "bad-request" }, 400);
  }
  const req: ReleaseRequest = {
    site_key,
    origin,
    errand_id,
    errand_title,
    requester,
    for_principal: principal,
  };

  const result = withStore((db) => db.transaction(() => decideRelease(db, req))());
  return json(result.body, result.status);
}
