import { NextRequest, NextResponse } from "next/server";
import { verifyAuthenticationResponse } from "@simplewebauthn/server";
import { dashboardAccounts } from "@/lib/accounts";
import { generateSessionToken, homeForUser, sessionCookieOptions } from "@/lib/api";
import {
  NO_RELYING_PARTY,
  findCredential,
  relyingParty,
  takeChallenge,
  updateCounter,
} from "@/lib/passkeys";

/**
 * Step 2 of signing in with a passkey. On success this mints exactly the same
 * signed session cookie the password route mints, so everything downstream —
 * middleware, account confinement, write attribution: is unchanged and
 * unaware of how the session was obtained.
 */
export async function POST(request: NextRequest) {
  if (!process.env.SESSION_SECRET) {
    return NextResponse.json({ error: "Server misconfigured: login is disabled" }, { status: 500 });
  }
  const rp = relyingParty(request.headers);
  if (!rp) return NextResponse.json({ error: NO_RELYING_PARTY }, { status: 409 });
  const body = await request.json().catch(() => null);
  if (!body?.response?.id || typeof body.handle !== "string") {
    return NextResponse.json({ error: "Malformed request" }, { status: 400 });
  }

  const expectedChallenge = takeChallenge(`login:${body.handle}`);
  if (!expectedChallenge) {
    return NextResponse.json(
      { error: "That sign-in expired. Try again." },
      { status: 400 }
    );
  }

  const stored = findCredential(body.response.id);
  // A passkey outlives its account: one removed from the config no longer signs in.
  if (!stored || !dashboardAccounts().includes(stored.username.toLowerCase())) {
    return NextResponse.json({ error: "Unknown passkey" }, { status: 401 });
  }

  let verification;
  try {
    verification = await verifyAuthenticationResponse({
      response: body.response,
      expectedChallenge,
      expectedOrigin: rp.origins,
      expectedRPID: rp.rpID,
      requireUserVerification: true,
      credential: {
        id: stored.id,
        publicKey: new Uint8Array(Buffer.from(stored.publicKey, "base64url")),
        counter: stored.counter,
        transports: stored.transports as any,
      },
    });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Verification failed" },
      { status: 401 }
    );
  }

  if (!verification.verified) {
    return NextResponse.json({ error: "Verification failed" }, { status: 401 });
  }

  updateCounter(stored.id, verification.authenticationInfo.newCounter);

  const response = NextResponse.json({
    verified: true,
    username: stored.username,
    // Same redirect contract the password route uses, so the login page does
    // not need to know which method it just used.
    home: homeForUser(stored.username),
  });

  response.cookies.set(
    "karakos_session",
    generateSessionToken(stored.username),
    sessionCookieOptions(),
  );

  return response;
}
