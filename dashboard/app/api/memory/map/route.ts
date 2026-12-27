import { NextRequest } from "next/server";
import { fetchGraphMap } from "@/lib/memoryBackend";
import { memoryGuard, memoryResponse } from "../guard";

// GET /graph/map — returns entities with server-computed positions and links.
export async function GET(request: NextRequest) {
  const denied = memoryGuard(request);
  if (denied) return denied;
  return memoryResponse(await fetchGraphMap());
}
