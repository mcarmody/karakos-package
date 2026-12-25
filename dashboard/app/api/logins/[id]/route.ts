import { NextRequest } from "next/server";
import {
  badRequest,
  isString,
  json,
  keyOrResponse,
  notFound,
  principalOf,
  readObject,
} from "@/lib/logins/api";
import { ASK_ID_RE, resolveForSave } from "@/lib/logins/asks";
import { isOwner } from "@/lib/logins/principal";
import { seal } from "@/lib/logins/seal";
import {
  addEvent,
  getVisible,
  isUniqueViolation,
  nowSec,
  parseLoginUrl,
  parseOrigins,
  viewOf,
  withStore,
} from "@/lib/logins/store";

export const dynamic = "force-dynamic";

const ID_RE = /^[0-9a-f]{24}$/;
const SITE_KEY_RE = /^[a-z0-9][a-z0-9-]{0,62}$/;
const FIELDS = [
  "label",
  "login_url",
  "site_key",
  "username",
  "password",
  "agent_use",
  "owner",
  "extra_origins",
  "paused",
] as const;

type Ctx = { params: Promise<{ id: string }> };

/** PATCH /api/logins/<id>: change a login. The password is write-only. */
export async function PATCH(request: NextRequest, ctx: Ctx) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const { id } = await ctx.params;
  if (!ID_RE.test(id)) return notFound();
  const body = await readObject(request);
  if (!body) return badRequest("body");
  const given = FIELDS.filter((f) => body[f] !== undefined);
  if (given.length === 0) return badRequest("no-fields");
  // A new password saved from /logins/save/<askId>, or a retry from the login page, closes that ask too.
  if (body.ask_id !== undefined && (typeof body.ask_id !== "string" || !ASK_ID_RE.test(body.ask_id))) {
    return badRequest("ask_id");
  }
  // A retry ("paused": false) answers the ask the same way a new password does.
  const askId =
    typeof body.ask_id === "string" && (body.password !== undefined || body.paused === false) ? body.ask_id : null;
  // A new password is a save; clearing a pause with no password is a retry. Read now: the
  // plaintext is cleared from body once it is sealed.
  const askAction = body.password !== undefined ? "saved" : "retry";

  // Validate everything before touching the store.
  const set: Record<string, string | number | null> = {};
  if (body.label !== undefined) {
    if (!isString(body.label, 1, 200)) return badRequest("label");
    set.label = body.label;
  }
  if (body.login_url !== undefined) {
    const url = parseLoginUrl(body.login_url);
    if (!url) return badRequest("login_url");
    set.login_url = url.url;
    set.origin = url.origin;
  }
  if (body.site_key !== undefined) {
    if (typeof body.site_key !== "string" || !SITE_KEY_RE.test(body.site_key)) {
      return badRequest("site_key");
    }
    set.site_key = body.site_key;
  }
  if (body.username !== undefined) {
    if (!isString(body.username, 1, 320)) return badRequest("username");
    set.username = body.username;
  }
  if (body.agent_use !== undefined) {
    if (typeof body.agent_use !== "boolean") return badRequest("agent_use");
    set.agent_use = body.agent_use ? 1 : 0;
  }
  if (body.owner !== undefined) {
    if (!isOwner(body.owner) || (body.owner !== "shared" && body.owner !== who.principal)) {
      return badRequest("owner");
    }
    set.owner = body.owner;
  }
  if (body.extra_origins !== undefined) {
    const origins = parseOrigins(body.extra_origins);
    if (!origins) return badRequest("extra_origins");
    set.extra_origins = JSON.stringify(origins);
  }
  let clearPause = false;
  if (body.paused !== undefined) {
    if (body.paused !== false) return badRequest("paused");
    clearPause = true;
  }
  let passwordCt: string | null = null;
  if (body.password !== undefined) {
    if (typeof body.password !== "string" || body.password.length < 1 || body.password.length > 1024) {
      return badRequest("password");
    }
    const key = keyOrResponse();
    if (key instanceof Response) return key;
    passwordCt = seal(key, id, "password", body.password);
    body.password = undefined; // the plaintext is not kept past sealing
    set.password_ct = passwordCt;
    clearPause = true;
  }
  if (clearPause) {
    set.paused = 0;
    set.paused_reason = null;
  }

  const res = withStore((db) => {
    const row = getVisible(db, id, who.principal);
    if (!row) return notFound();
    set.updated_at = nowSec();
    set.updated_by = who.principal;
    const cols = Object.keys(set);
    try {
      db.transaction(() => {
        db.prepare(`UPDATE logins SET ${cols.map((c) => `${c} = ?`).join(", ")} WHERE id = ?`).run(
          ...cols.map((c) => set[c]),
          id
        );
        addEvent(db, {
          login_id: id,
          kind: "update",
          principal_or_agent: who.principal,
          // Field names only, never a value.
          step: given.join(","),
        });
        if (typeof set.owner === "string" && set.owner !== row.owner) {
          addEvent(db, {
            login_id: id,
            kind: "owner_change",
            principal_or_agent: who.principal,
            step: `${row.owner}->${set.owner}`,
          });
        }
      })();
    } catch (err) {
      if (!isUniqueViolation(err)) throw err;
      const next = {
        site_key: (set.site_key as string | undefined) ?? row.site_key,
        username: (set.username as string | undefined) ?? row.username,
        owner: (set.owner as string | undefined) ?? row.owner,
      };
      const dup = db
        .prepare("SELECT id FROM logins WHERE site_key = ? AND username = ? AND owner = ?")
        .get(next.site_key, next.username, next.owner) as { id: string } | undefined;
      return json({ error: "exists", id: dup?.id }, 409);
    }
    return json({ login: viewOf(db, getVisible(db, id, who.principal)!) });
  });
  if (res.status === 200 && askId) {
    const siteKey = (set.site_key as string | undefined) ?? withStore((db) => getVisible(db, id, who.principal)?.site_key);
    if (siteKey) void resolveForSave({ principal: who.principal, askId, siteKey, action: askAction }).catch(() => undefined);
  }
  return res;
}

/** DELETE /api/logins/<id>: write the delete event, then remove the row. */
export async function DELETE(request: NextRequest, ctx: Ctx) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const { id } = await ctx.params;
  if (!ID_RE.test(id)) return notFound();
  return withStore((db) => {
    if (!getVisible(db, id, who.principal)) return notFound();
    db.transaction(() => {
      addEvent(db, { login_id: id, kind: "delete", principal_or_agent: who.principal });
      db.prepare("DELETE FROM logins WHERE id = ?").run(id);
    })();
    return json({ ok: true });
  });
}
