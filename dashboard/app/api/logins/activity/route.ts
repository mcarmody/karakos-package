import { NextRequest } from "next/server";
import { badRequest, json, principalOf } from "@/lib/logins/api";
import { activityFor } from "@/lib/logins/events";
import { nowSec, withStore } from "@/lib/logins/store";

export const dynamic = "force-dynamic";

/** GET /api/logins/activity?days=1..30 (default 7): events on the logins the caller may see. */
export async function GET(request: NextRequest) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const raw = new URL(request.url).searchParams.get("days");
  let days = 7;
  if (raw !== null) {
    if (!/^\d{1,2}$/.test(raw)) return badRequest("days");
    days = Number(raw);
    if (days < 1 || days > 30) return badRequest("days");
  }
  const since = nowSec() - days * 86400;
  return json({ events: withStore((db) => activityFor(db, who.principal, since)) });
}
