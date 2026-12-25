import { NextRequest } from "next/server";
import { json, notFound, principalOf, readObject } from "@/lib/logins/api";
import { ASK_ID_RE, resolveForSave } from "@/lib/logins/asks";
import { browserAvailable, startTry } from "@/lib/logins/fill";
import { getVisible, withStore } from "@/lib/logins/store";

export const dynamic = "force-dynamic";

const ID_RE = /^[0-9a-f]{24}$/;

type Ctx = { params: Promise<{ id: string }> };

/**
 * POST /api/logins/<id>/try: ask the house browser to sign in with the saved
 * login once. Clears a pause first ("It's right, try again" is this action).
 * Replies 202 {run} at once; GET /try/<run> carries the outcome. An optional
 * body {ask_id} also resolves that login ask. While no browser service answers
 * this is `browser_unavailable` and nothing changes.
 */
export async function POST(request: NextRequest, ctx: Ctx) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const { id } = await ctx.params;
  if (!ID_RE.test(id)) return notFound();
  if (!(await browserAvailable())) {
    return withStore((db) => getVisible(db, id, who.principal))
      ? json({ error: "browser_unavailable" }, 503)
      : notFound();
  }

  // An optional body {ask_id}: an empty or invalid body is no ask.
  const body = await readObject(request);
  const askId = typeof body?.ask_id === "string" && ASK_ID_RE.test(body.ask_id) ? body.ask_id : null;

  const row = withStore((db) => {
    const found = getVisible(db, id, who.principal);
    if (!found) return undefined;
    db.prepare("UPDATE logins SET paused = 0, paused_reason = NULL WHERE id = ?").run(id);
    return found;
  });
  if (!row) return notFound();

  const run = startTry(row.id, row.site_key, who.principal, row.login_url);
  // The retry answers the login ask: resolving it buzzes the requesting agent. Refused asks are skipped inside.
  if (askId) void resolveForSave({ principal: who.principal, askId, siteKey: row.site_key, action: "retry" }).catch(() => undefined);
  return json({ run }, 202);
}
