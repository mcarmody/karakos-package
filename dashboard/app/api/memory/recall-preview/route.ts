import { NextRequest, NextResponse } from "next/server";
import { fetchRecallPreview } from "@/lib/memoryBackend";
import { memoryGuard, memoryResponse } from "../guard";

const MESSAGE_MAX = 2000;

// POST /graph/recall-preview: the facts an agent would get for a message.
export async function POST(request: NextRequest) {
  const denied = memoryGuard(request);
  if (denied) return denied;
  const body: unknown = await request.json().catch(() => null);
  const message = (body as { message?: unknown } | null)?.message;
  if (typeof message !== "string") {
    return NextResponse.json({ error: "message must be a string" }, { status: 400 });
  }
  if (message.length > MESSAGE_MAX) {
    return NextResponse.json({ error: `message is too long (max ${MESSAGE_MAX} characters)` }, { status: 400 });
  }
  return memoryResponse(await fetchRecallPreview(message));
}
