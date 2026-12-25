import { NextRequest, NextResponse } from "next/server";
import { generateAuthenticationOptions } from "@simplewebauthn/server";
import { NO_RELYING_PARTY, putChallenge, relyingParty } from "@/lib/passkeys";
import * as crypto from "crypto";

/**
 * Step 1 of signing in with a passkey. Deliberately unauthenticated — this is
 * the endpoint that replaces the password prompt.
 *
 * No allowCredentials list is sent. Credentials are enrolled as discoverable
 * (residentKey: "required"), so the phone already knows which passkey belongs
 * to this site and offers it directly. Sending the list would also leak, to
 * anyone who can reach the dashboard, exactly how many accounts exist and what
 * their credential IDs are.
 */
export async function POST(request: NextRequest) {
  const rp = relyingParty(request.headers);
  if (!rp) return NextResponse.json({ error: NO_RELYING_PARTY }, { status: 409 });
  const options = await generateAuthenticationOptions({
    rpID: rp.rpID,
    userVerification: "required",
  });

  // The challenge is keyed by a random handle returned to the caller rather
  // than by username, because at this point nobody has claimed a username yet.
  const handle = crypto.randomBytes(16).toString("base64url");
  putChallenge(`login:${handle}`, options.challenge);

  return NextResponse.json({ handle, options });
}

export const dynamic = "force-dynamic";

/** Whether the sign-in page should offer a passkey on this address. */
export async function GET(request: NextRequest) {
  return NextResponse.json({ available: relyingParty(request.headers) !== null });
}
