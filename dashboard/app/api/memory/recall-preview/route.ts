import { NextRequest, NextResponse } from "next/server";
import { fetchRecallPreview } from "@/lib/memoryBackend";
import { memoryGuard, memoryResponse } from "../guard";

// POST /graph/recall-preview — returns what the agent would recall for a message.
export async function POST(request: NextRequest) {
  const denied = memoryGuard(request);
  if (denied) return denied;
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "invalid JSON body" }, { status: 400 });
  }
  const message =
    body && typeof body === "object" && "message" in body && typeof (body as { message: unknown }).message === "string"
      ? (body as { message: string }).message
      : body && typeof body === "object" && "query" in body && typeof (body as { query: unknown }).query === "string"
        ? (body as { query: string }).query
        : null;
  if (message === null) {
    return NextResponse.json({ error: "message must be a string" }, { status: 400 });
  }
  if (message.length > 2000) {
    return NextResponse.json({ error: "message is too long (max 2000 characters)" }, { status: 400 });
  }
  return memoryResponse(await fetchRecallPreview(message));
}
