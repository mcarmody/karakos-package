import { NextRequest, NextResponse } from "next/server";
import { readFileSync } from "fs";
import { basename } from "path";
import { isAuthenticated, sessionUser, unauthorizedResponse } from "@/lib/api";
import { resolveAttachmentPath } from "@/lib/chatAttachments";
import { AGENT_SERVER_DB, openDb } from "@/lib/db";
import { permissionsFor } from "@/lib/permissions";
import { forbidden, visibleChannels } from "@/lib/visibleChannels";

export const dynamic = "force-dynamic";

const TYPES: Record<string, string> = {
  png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif",
  webp: "image/webp", heic: "image/heic", pdf: "application/pdf", txt: "text/plain",
};

/** Is this file part of a message a limited account may read? */
async function fileVisible(session: string, path: string): Promise<boolean> {
  const view = await visibleChannels(session);
  if (!view) return false;
  // The stored JSON holds the path; the upload's random prefix makes the name unique.
  const needle = basename(path);
  const db = await openDb(AGENT_SERVER_DB);
  try {
    const tables = (
      await db.all<Array<{ name: string }>>("SELECT name FROM sqlite_master WHERE type='table'")
    ).map((r) => r.name);
    for (const table of ["message_queue", "channel_messages"]) {
      if (!tables.includes(table)) continue;
      const rows = await db.all<Array<{ agent: string | null; channel_id: string | null }>>(
        `SELECT agent, channel_id FROM ${table} WHERE instr(COALESCE(attachments, ''), ?) > 0`,
        needle
      );
      const seen = rows.some((r) => {
        const channelId = String(r.channel_id ?? "0");
        if (r.agent && !view.mayUseAgent(r.agent)) return false;
        return channelId === "0" || channelId === "" ? Boolean(r.agent) : Boolean(view.channel(channelId));
      });
      if (seen) return true;
    }
    return false;
  } finally {
    await db.close();
  }
}

// Serves files from data/attachments only (realpath-checked). Images inline;
// everything else forced to download so an uploaded .html can't run here.
export async function GET(request: NextRequest) {
  const session = request.cookies.get("karakos_session")?.value;
  if (!session || !isAuthenticated(session)) {
    return unauthorizedResponse();
  }
  const p = request.nextUrl.searchParams.get("path") ?? "";
  const real = resolveAttachmentPath(p);
  if (!real) return NextResponse.json({ error: "Not found" }, { status: 404 });
  if (permissionsFor(sessionUser(session)).agents !== "*" && !(await fileVisible(session, real))) {
    return forbidden();
  }
  const ext = (real.split(".").pop() || "").toLowerCase();
  const type = TYPES[ext] ?? "application/octet-stream";
  const inline = type.startsWith("image/") && type !== "image/svg+xml";
  return new Response(readFileSync(real), {
    headers: {
      "Content-Type": type,
      "Content-Disposition": `${inline ? "inline" : "attachment"}; filename="${basename(real).replace(/"/g, "")}"`,
      "X-Content-Type-Options": "nosniff",
      "Cache-Control": "private, max-age=86400",
    },
  });
}
