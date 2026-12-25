"use client";

import { useCallback, useEffect, useState } from "react";
import {
  startRegistration,
  browserSupportsWebAuthn,
} from "@simplewebauthn/browser";
import {
  OK,
  ERR,
  WARN,
  fieldStyle,
  FilledPill,
  GhostPill,
  SectionLabel,
  slipFar,
  INPUT_FONT,
} from "@/app/components/lamplight-ui";

type Passkey = {
  id: string;
  deviceName: string;
  createdAt: string;
  lastUsedAt: string | null;
};

/**
 * Enrol and manage passkeys. Reached while already signed in — enrolling a
 * face against an account you have not proved you own is the one thing this
 * flow must never allow, so the API refuses without a session and this page
 * sits behind the same middleware as everything else.
 */
export default function PasskeysPage() {
  const [passkeys, setPasskeys] = useState<Passkey[]>([]);
  const [deviceName, setDeviceName] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [supported, setSupported] = useState(true);

  const load = useCallback(async () => {
    const res = await fetch("/api/auth/passkey/list");
    if (!res.ok) return;
    const body = await res.json();
    setPasskeys(body.passkeys || []);
  }, []);

  useEffect(() => {
    setSupported(browserSupportsWebAuthn());
    load();
  }, [load]);

  const enrol = async () => {
    setError("");
    setStatus("");
    setBusy(true);
    try {
      const optRes = await fetch("/api/auth/passkey/register/options", {
        method: "POST",
      });
      const options = await optRes.json();
      if (!optRes.ok) {
        throw new Error(
          options?.error === "passkeys-need-https"
            ? "Passkeys work only over HTTPS, or as localhost on the computer that runs the dashboard."
            : options?.error || "Could not start enrolment"
        );
      }

      const attestation = await startRegistration({ optionsJSON: options });

      const verifyRes = await fetch("/api/auth/passkey/register/verify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          response: attestation,
          deviceName: deviceName.trim(),
        }),
      });
      const body = await verifyRes.json().catch(() => ({}));
      if (!verifyRes.ok) throw new Error(body?.error || "Enrolment failed");

      setStatus("This device can now sign in with a passkey.");
      setDeviceName("");
      load();
    } catch (err) {
      if (err instanceof Error && err.name === "NotAllowedError") {
        setError("");
      } else if (err instanceof Error && err.name === "InvalidStateError") {
        // excludeCredentials matched: this device ALREADY holds a synced
        // copy of an enrolled passkey (iCloud Keychain shares the phone's
        // passkey with every signed-in Apple device). Nothing to add —
        // the existing passkey works here as-is.
        setError(
          "This device already has your passkey — iCloud synced it from " +
          "your other device. No need to add another; just use it to sign in."
        );
      } else {
        setError(err instanceof Error ? err.message : "Enrolment failed");
      }
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string) => {
    setError("");
    setStatus("");
    const res = await fetch("/api/auth/passkey/list", {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    });
    if (res.ok) {
      setStatus("Passkey removed.");
      load();
    } else {
      setError("Could not remove that passkey.");
    }
  };

  return (
    <div className="max-w-2xl mx-auto p-6">
      <h1 className="text-2xl font-semibold mb-2" style={{ color: "var(--text-primary)" }}>
        Passkeys
      </h1>
      <p className="text-sm mb-6" style={{ color: "var(--text-secondary)" }}>
        A passkey replaces the password on this device with its fingerprint, face or PIN check.
        Enrol each device once. The password keeps working everywhere, and is
        the only way in over the LAN address, where passkeys are unavailable.
      </p>

      {!supported && (
        <p className="text-sm mb-6" style={{ color: WARN }}>
          This browser cannot use passkeys here. That is usually because the
          dashboard was opened over plain HTTP rather than the https address.
        </p>
      )}

      {supported && (
        <div className="mb-6" style={{ ...slipFar, padding: 16 }}>
          <label
            htmlFor="deviceName"
            className="block text-sm mb-1"
            style={{ color: "var(--text-secondary)" }}
          >
            Name this device
          </label>
          <input
            id="deviceName"
            value={deviceName}
            onChange={(e) => setDeviceName(e.target.value)}
            placeholder="iPhone"
            className="press w-full mb-3"
            style={{ ...fieldStyle, fontSize: INPUT_FONT, borderRadius: 10 }}
          />
          <FilledPill
            label={busy ? "Waiting for your device…" : "Add this device"}
            onClick={enrol}
            disabled={busy}
            color="var(--accent)"
          />
        </div>
      )}

      {status && <p className="text-sm mb-4" style={{ color: OK }}>{status}</p>}
      {error && <p className="text-sm mb-4" style={{ color: ERR }}>{error}</p>}

      <SectionLabel style={{ marginBottom: 12 }}>enrolled devices</SectionLabel>
      {passkeys.length === 0 ? (
        <p className="text-sm" style={{ color: "var(--text-muted)" }}>None yet.</p>
      ) : (
        <ul className="space-y-2">
          {passkeys.map((p) => (
            <li
              key={p.id}
              className="flex items-center justify-between"
              style={{ ...slipFar, padding: "12px 16px" }}
            >
              <div>
                <div style={{ color: "var(--text-primary)" }}>{p.deviceName}</div>
                <div className="text-xs mt-0.5" style={{ color: "var(--text-muted)" }}>
                  Added {new Date(p.createdAt).toLocaleDateString()}
                  {p.lastUsedAt
                    ? ` · last used ${new Date(p.lastUsedAt).toLocaleDateString()}`
                    : " · never used"}
                </div>
              </div>
              <GhostPill label="Remove" onClick={() => remove(p.id)} color={ERR} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
