import { NextRequest } from "next/server";
import { json, notFound, principalOf } from "@/lib/logins/api";
import { RUN_RE, getRun, refreshProgress } from "@/lib/logins/fill";
import { getVisible, withStore } from "@/lib/logins/store";

export const dynamic = "force-dynamic";

const ID_RE = /^[0-9a-f]{24}$/;

type Ctx = { params: Promise<{ id: string; run: string }> };

/** GET /api/logins/<id>/try/<run>: where a Try stands. Pending runs also ask the browser service for its step. */
export async function GET(request: NextRequest, ctx: Ctx) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const { id, run } = await ctx.params;
  if (!ID_RE.test(id) || !RUN_RE.test(run)) return notFound();
  if (!withStore((db) => getVisible(db, id, who.principal))) return notFound();

  const entry = getRun(run, id, who.principal);
  if (!entry) return notFound();
  await refreshProgress(run, entry);
  return json({
    state: entry.state,
    step: entry.step,
    site_message: entry.site_message,
    done: entry.done,
  });
}
