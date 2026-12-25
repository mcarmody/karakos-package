import { NextRequest, NextResponse } from "next/server";
import { verifyRegistrationResponse } from "@simplewebauthn/server";
import { passkeyUser } from "@/lib/passkeyUser";
import { NO_RELYING_PARTY, relyingParty, saveCredential, takeChallenge } from "@/lib/passkeys";

/** Step 2 of enrolling a device: check what the authenticator sent back. */
export async function POST(request: NextRequest) {
  const username = passkeyUser(request, "Sign in with your password before adding a passkey.");
  if (username instanceof Response) return username;
  const rp = relyingParty(request.headers);
  if (!rp) return NextResponse.json({ error: NO_RELYING_PARTY }, { status: 409 });

  const body = await request.json().catch(() => null);
  if (!body?.response) {
    return NextResponse.json({ error: "Malformed request" }, { status: 400 });
  }

  const expectedChallenge = takeChallenge(`reg:${username.toLowerCase()}`);
  if (!expectedChallenge) {
    return NextResponse.json(
      { error: "That enrolment expired. Start again." },
      { status: 400 }
    );
  }

  let verification;
  try {
    verification = await verifyRegistrationResponse({
      response: body.response,
      expectedChallenge,
      expectedOrigin: rp.origins,
      expectedRPID: rp.rpID,
      requireUserVerification: true,
    });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Verification failed" },
      { status: 400 }
    );
  }

  if (!verification.verified || !verification.registrationInfo) {
    return NextResponse.json({ error: "Verification failed" }, { status: 400 });
  }

  const { credential } = verification.registrationInfo;

  saveCredential({
    id: credential.id,
    // Stored base64url because JSON cannot hold a Uint8Array and round-tripping
    // it through a plain array bloats the file for no gain.
    publicKey: Buffer.from(credential.publicKey).toString("base64url"),
    counter: credential.counter,
    username,
    deviceName:
      typeof body.deviceName === "string" && body.deviceName.trim()
        ? body.deviceName.trim().slice(0, 60)
        : "Unnamed device",
    transports: credential.transports,
    createdAt: new Date().toISOString(),
    lastUsedAt: null,
  });

  return NextResponse.json({ verified: true });
}
