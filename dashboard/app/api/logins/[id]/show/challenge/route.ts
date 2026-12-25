import { NextRequest } from "next/server";
import { generateAuthenticationOptions } from "@simplewebauthn/server";
import { json, notFound, principalOf } from "@/lib/logins/api";
import { putShowChallenge } from "@/lib/logins/show";
import { getVisible, withStore } from "@/lib/logins/store";
import { NO_RELYING_PARTY, listCredentials, relyingParty } from "@/lib/passkeys";

export const dynamic = "force-dynamic";

const ID_RE = /^[0-9a-f]{24}$/;

type Ctx = { params: Promise<{ id: string }> };

/**
 * POST /api/logins/<id>/show/challenge: a fresh WebAuthn challenge for one
 * Show, bound to this login and this session. Single use, two minutes.
 */
export async function POST(request: NextRequest, ctx: Ctx) {
  const who = principalOf(request);
  if (who instanceof Response) return who;
  const { id } = await ctx.params;
  if (!ID_RE.test(id)) return notFound();
  if (!withStore((db) => getVisible(db, id, who.principal))) return notFound();

  const rp = relyingParty(request.headers);
  if (!rp) return json({ error: NO_RELYING_PARTY }, 409);

  // Only this account's own passkeys may answer.
  const creds = listCredentials(who.principal);
  if (creds.length === 0) return json({ error: "no-passkey" }, 409);

  const options = await generateAuthenticationOptions({
    rpID: rp.rpID,
    userVerification: "required",
    allowCredentials: creds.map((c) => ({
      id: c.id,
      transports: c.transports as AuthenticatorTransport[] | undefined,
    })),
  });
  const handle = putShowChallenge(
    options.challenge,
    id,
    who.principal,
    request.cookies.get("karakos_session")?.value ?? ""
  );
  return json({ handle, options });
}
