import { NextRequest, NextResponse } from "next/server";
import { generateRegistrationOptions } from "@simplewebauthn/server";
import { passkeyUser } from "@/lib/passkeyUser";
import { NO_RELYING_PARTY, RP_NAME, listCredentials, putChallenge, relyingParty } from "@/lib/passkeys";

/**
 * Step 1 of enrolling a device.
 *
 * Requires an existing password session. Middleware lets /api/auth/* through
 * unauthenticated so the login endpoints are reachable, which means the check
 * has to happen HERE: without it, anyone who can reach the dashboard could
 * enrol their own face against an account and never need the password.
 */
export async function POST(request: NextRequest) {
  const username = passkeyUser(request, "Sign in with your password before adding a passkey.");
  if (username instanceof Response) return username;
  const rp = relyingParty(request.headers);
  if (!rp) return NextResponse.json({ error: NO_RELYING_PARTY }, { status: 409 });

  const existing = listCredentials(username);

  const options = await generateRegistrationOptions({
    rpName: RP_NAME,
    rpID: rp.rpID,
    userName: username,
    userDisplayName: username,
    // No attestation: this is a household dashboard, not an enterprise that
    // needs to prove which model of authenticator was used. Asking for it
    // triggers extra consent prompts on some platforms for no benefit here.
    attestationType: "none",
    // Stops the OS silently enrolling a second passkey for a device that
    // already has one — it prompts "you already have a passkey" instead.
    excludeCredentials: existing.map((c) => ({
      id: c.id,
      transports: c.transports as any,
    })),
    authenticatorSelection: {
      // "platform" = the phone's own Face ID / Touch ID, not a USB key.
      authenticatorAttachment: "platform",
      // The point of the exercise: the credential lives on the device and is
      // discoverable, so signing in needs no username typed first.
      residentKey: "required",
      userVerification: "required",
    },
  });

  putChallenge(`reg:${username.toLowerCase()}`, options.challenge);

  return NextResponse.json(options);
}
