import { NextRequest } from "next/server";
import {
  badRequest,
  isString,
  json,
  keyOrResponse,
  principalOf,
  readObject,
} from "@/lib/logins/api";
import { ASK_ID_RE, resolveForSave } from "@/lib/logins/asks";
import { isOwner } from "@/lib/logins/principal";
import { seal } from "@/lib/logins/seal";
import {
  addEvent,
  getRow,
  isUniqueViolation,
  listFor,
  newId,
  nowSec,
  parseLoginUrl,
  viewOf,
  withStore,
} from "@/lib/logins/store";

export const dynamic = "force-dynamic";

/** GET /api/logins: the caller's own logins and the shared ones. Never a password or notes. */
export async function GET(request: NextRequest) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  return json({ logins: withStore((db) => listFor(db, who.principal)) });
}

/** POST /api/logins: create a login. The password and notes are sealed before they touch the database. */
export async function POST(request: NextRequest) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const body = await readObject(request);
  if (!body) return badRequest("body");

  const { owner, label, username, notes, agent_use } = body;
  if (!isOwner(owner) || (owner !== "shared" && owner !== who.principal)) {
    return badRequest("owner");
  }
  const url = parseLoginUrl(body.login_url);
  if (!url) return badRequest("login_url");
  if (!isString(username, 1, 320)) return badRequest("username");
  if (typeof body.password !== "string" || body.password.length < 1 || body.password.length > 1024) {
    return badRequest("password");
  }
  if (label !== undefined && !isString(label, 1, 200)) return badRequest("label");
  if (notes !== undefined && notes !== null && !isString(notes, 1, 8192)) return badRequest("notes");
  if (agent_use !== undefined && typeof agent_use !== "boolean") return badRequest("agent_use");
  // The save came from /logins/save/<askId>: close that ask once the login is stored.
  if (body.ask_id !== undefined && (typeof body.ask_id !== "string" || !ASK_ID_RE.test(body.ask_id))) {
    return badRequest("ask_id");
  }
  const askId = typeof body.ask_id === "string" ? body.ask_id : null;

  const key = keyOrResponse();
  if (key instanceof Response) return key;

  const id = newId();
  const passwordCt = seal(key, id, "password", body.password);
  body.password = undefined; // the plaintext is not kept past sealing
  const notesCt = typeof notes === "string" ? seal(key, id, "notes", notes) : null;
  const now = nowSec();

  const res = withStore((db) => {
    const dup = db
      .prepare("SELECT id FROM logins WHERE site_key = ? AND username = ? AND owner = ?")
      .get(url.siteKey, username, owner) as { id: string } | undefined;
    if (dup) return json({ error: "exists", id: dup.id }, 409);
    try {
      db.transaction(() => {
        db.prepare(
          `INSERT INTO logins (id, owner, site_key, label, login_url, origin, extra_origins, username,
             password_ct, notes_ct, agent_use, paused, paused_reason, created_at, updated_at, updated_by)
           VALUES (?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, 0, NULL, ?, ?, ?)`
        ).run(
          id,
          owner,
          url.siteKey,
          typeof label === "string" ? label : url.siteKey,
          url.url,
          url.origin,
          username,
          passwordCt,
          notesCt,
          agent_use === false ? 0 : 1,
          now,
          now,
          who.principal
        );
        addEvent(db, { login_id: id, kind: "create", principal_or_agent: who.principal });
      })();
    } catch (err) {
      if (isUniqueViolation(err)) return json({ error: "exists" }, 409);
      throw err;
    }
    return json({ login: viewOf(db, getRow(db, id)!) }, 201);
  });
  // Not awaited: a slow ask close never holds up the save, and a failed resolve never fails it.
  if (res.status === 201 && askId) {
    void resolveForSave({ principal: who.principal, askId, siteKey: url.siteKey }).catch(() => undefined);
  }
  return res;
}
