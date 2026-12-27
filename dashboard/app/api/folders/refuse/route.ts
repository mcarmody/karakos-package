import { NextRequest, NextResponse } from "next/server";
import { agentFetch } from "@/lib/api";
import { foldersWriteGuard, forward, json } from "../guard";

export const dynamic = "force-dynamic";

/** POST {id}: refuse a waiting request. There is no route that allows one: only the app outside can. */
export async function POST(request: NextRequest) {
  const denied = foldersWriteGuard(request);
  if (denied) return denied;
  const body = await request.json().catch(() => null);
  if (!body || typeof body.id !== "string" || !/^[0-9a-f]{10}$/.test(body.id)) {
    return NextResponse.json({ error: "Malformed request" }, { status: 400 });
  }
  return forward(agentFetch(`/folders/requests/${body.id}/settle`, { method: "POST", ...json({ state: "refused" }) }));
}
