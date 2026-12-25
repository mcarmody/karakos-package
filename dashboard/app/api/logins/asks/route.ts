import { NextRequest } from "next/server";
import { fetchPendingAsks } from "@/lib/asks";
import { json, principalOf } from "@/lib/logins/api";
import { countNeeding, requestsFor } from "@/lib/logins/asks";

export const dynamic = "force-dynamic";

/**
 * GET /api/logins/asks: how many login asks wait on the caller (for them, or for both).
 * A count only: no site, no sign-in page. Asks that cannot be read count as none.
 * With ?list=1 it also answers the requests (lib/logins/asks.ts requestsFor), and count is their length.
 */
export async function GET(request: NextRequest) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const { asks } = await fetchPendingAsks();
  if (request.nextUrl.searchParams.get("list") === "1") {
    const requests = requestsFor(asks, who.principal);
    return json({ count: requests.length, requests });
  }
  return json({ count: countNeeding(asks, who.principal) });
}
