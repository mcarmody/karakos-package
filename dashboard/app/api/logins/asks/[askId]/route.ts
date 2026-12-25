import { NextRequest } from "next/server";
import { fetchPendingAsks } from "@/lib/asks";
import { json, principalOf } from "@/lib/logins/api";
import { ASK_ID_RE, viewFor } from "@/lib/logins/asks";

export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ askId: string }> };

/**
 * GET /api/logins/asks/<askId>: what the link /logins/save/<askId> finds, for the caller.
 * `pending` carries the site, sign-in page, account and errand title for the Save sheet.
 * `other` (an ask for another account alone) carries a name and the site's name, nothing else.
 * `gone` is any ask that is not pending, unknown or not a login ask.
 */
export async function GET(request: NextRequest, ctx: Ctx) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const { askId } = await ctx.params;
  if (!ASK_ID_RE.test(askId)) return json({ state: "gone" });
  const { asks } = await fetchPendingAsks();
  return json(viewFor(asks, askId, who.principal));
}
