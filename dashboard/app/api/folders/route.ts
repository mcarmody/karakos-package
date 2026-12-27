import { NextRequest } from "next/server";
import { agentFetch } from "@/lib/api";
import { foldersGuard, forward } from "./guard";

export const dynamic = "force-dynamic";

/** GET: the shared folders and the requests that wait. */
export async function GET(request: NextRequest) {
  return foldersGuard(request) ?? forward(agentFetch("/folders", { cache: "no-store" }));
}
