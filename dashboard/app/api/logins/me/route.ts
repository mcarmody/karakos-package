import { NextRequest } from "next/server";
import { json, principalOf } from "@/lib/logins/api";
import { browserAvailable } from "@/lib/logins/fill";
import { principals } from "@/lib/logins/principal";

export const dynamic = "force-dynamic";

/**
 * GET /api/logins/me: the caller's principal, so the screens know whose "me" is,
 * the accounts that can own a login, and whether the browser service answers.
 */
export async function GET(request: NextRequest) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  return json({ principal: who.principal, accounts: principals(), browser: await browserAvailable() });
}
