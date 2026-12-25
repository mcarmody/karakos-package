import { NextRequest } from "next/server";
import { json, notFound, principalOf } from "@/lib/logins/api";
import { eventsFor } from "@/lib/logins/events";
import { getVisible, withStore } from "@/lib/logins/store";

export const dynamic = "force-dynamic";

const ID_RE = /^[0-9a-f]{24}$/;

type Ctx = { params: Promise<{ id: string }> };

/** GET /api/logins/<id>/events: the last 50 events of one login the caller may see. */
export async function GET(request: NextRequest, ctx: Ctx) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const { id } = await ctx.params;
  if (!ID_RE.test(id)) return notFound();
  return withStore((db) => {
    if (!getVisible(db, id, who.principal)) return notFound();
    return json({ events: eventsFor(db, id, 50) });
  });
}
