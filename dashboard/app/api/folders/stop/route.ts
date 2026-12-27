import { NextRequest, NextResponse } from "next/server";
import { agentFetch } from "@/lib/api";
import { foldersWriteGuard, forward, json } from "../guard";

export const dynamic = "force-dynamic";

/** POST {mount}: stop sharing one folder. Less access, so one press; the app outside does the rest. */
export async function POST(request: NextRequest) {
  const denied = foldersWriteGuard(request);
  if (denied) return denied;
  const body = await request.json().catch(() => null);
  if (!body || typeof body.mount !== "string" || !body.mount) {
    return NextResponse.json({ error: "Malformed request" }, { status: 400 });
  }
  return forward(agentFetch("/folders/stops", { method: "POST", ...json({ mount: body.mount }) }));
}
