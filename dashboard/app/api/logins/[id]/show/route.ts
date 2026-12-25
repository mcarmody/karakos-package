import { NextRequest } from "next/server";
import { verifyAuthenticationResponse } from "@simplewebauthn/server";
import { json, keyOrResponse, notFound, principalOf, readObject } from "@/lib/logins/api";
import { OpenError, open } from "@/lib/logins/seal";
import { SHOWS_PER_HOUR, showsInLastHour, takeShowChallenge } from "@/lib/logins/show";
import { addEvent, getVisible, withStore } from "@/lib/logins/store";
import { NO_RELYING_PARTY, findCredential, relyingParty, updateCounter } from "@/lib/passkeys";

export const dynamic = "force-dynamic";

const ID_RE = /^[0-9a-f]{24}$/;

type Ctx = { params: Promise<{ id: string }> };

const refused = () => json({ error: "verification-failed" }, 403);

/**
 * POST /api/logins/<id>/show: reveal the password behind a passkey check.
 * Body `{handle, response}`: the challenge route's handle and the WebAuthn
 * assertion. Ten shows an hour per login, and a `show` event is written before
 * the password is returned. The body is never logged.
 */
export async function POST(request: NextRequest, ctx: Ctx) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const { id } = await ctx.params;
  if (!ID_RE.test(id)) return notFound();

  const visible = withStore((db) => {
    const row = getVisible(db, id, who.principal);
    return row ? { overLimit: showsInLastHour(db, id) >= SHOWS_PER_HOUR } : null;
  });
  if (!visible) return notFound();
  if (visible.overLimit) return json({ error: "rate-limited" }, 429);
  const rp = relyingParty(request.headers);
  if (!rp) return json({ error: NO_RELYING_PARTY }, 409);

  const body = await readObject(request);
  const response = body?.response as { id?: unknown } | undefined;
  if (!body || typeof body.handle !== "string" || !response || typeof response.id !== "string") {
    return refused();
  }

  const expectedChallenge = takeShowChallenge(
    body.handle,
    id,
    who.principal,
    request.cookies.get("karakos_session")?.value ?? ""
  );
  if (!expectedChallenge) return refused();

  const stored = findCredential(response.id);
  if (!stored || stored.username.toLowerCase() !== who.principal) return refused();

  try {
    const verification = await verifyAuthenticationResponse({
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      response: body.response as any,
      expectedChallenge,
      expectedOrigin: rp.origins,
      expectedRPID: rp.rpID,
      requireUserVerification: true,
      credential: {
        id: stored.id,
        publicKey: new Uint8Array(Buffer.from(stored.publicKey, "base64url")),
        counter: stored.counter,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        transports: stored.transports as any,
      },
    });
    if (!verification.verified) return refused();
    updateCounter(stored.id, verification.authenticationInfo.newCounter);
  } catch {
    return refused();
  }

  const key = keyOrResponse();
  if (key instanceof Response) return key;

  return withStore((db) => {
    const row = getVisible(db, id, who.principal);
    if (!row) return notFound();
    let password: string;
    try {
      password = open(key, row.id, "password", row.password_ct);
    } catch (err) {
      if (err instanceof OpenError) return json({ error: "open-failed" }, 500);
      throw err;
    }
    addEvent(db, {
      login_id: id,
      kind: "show",
      principal_or_agent: who.principal,
      state: "shown",
    });
    return json({ password });
  });
}
