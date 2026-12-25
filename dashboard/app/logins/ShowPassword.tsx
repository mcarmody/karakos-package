"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { browserSupportsWebAuthn, startAuthentication } from "@simplewebauthn/browser";
import { showChallenge, showPassword } from "./lib/loginsClient";
import { BUTTON, ERROR, NOTE } from "./fieldStyles";

export const SHOW_SECONDS = 30;
export const NO_PASSKEY_NOTE =
  "This browser has no passkey for the dashboard, so it can't show passwords. Show it on your phone, or";
export const NEEDS_HTTPS_NOTE =
  "Showing a password needs a passkey, and passkeys work only over HTTPS. Open the dashboard at its https address, or as localhost on the computer that runs it.";

export interface ShowPasswordProps {
  loginId: string;
  disabled?: boolean;
}

/**
 * Show password: challenge, passkey prompt, then the password in monospace for
 * 30 s. It is held in state only while shown, and is dropped on the timer, on
 * `visibilitychange` and when the component unmounts (a route change). Nothing
 * here logs.
 */
export default function ShowPassword({ loginId, disabled }: ShowPasswordProps) {
  const [password, setPassword] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [noPasskey, setNoPasskey] = useState(false);
  const [needsHttps, setNeedsHttps] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const aliveRef = useRef(true);

  const hide = useCallback(() => {
    setPassword(null);
    setCopied(false);
  }, []);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  useEffect(() => {
    hide();
    setError(null);
    setNoPasskey(false);
    setNeedsHttps(false);
  }, [loginId, hide]);

  useEffect(() => {
    if (password === null) return;
    const timer = window.setTimeout(hide, SHOW_SECONDS * 1000);
    const onVisibility = () => {
      if (document.visibilityState === "hidden") hide();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [password, hide]);

  const show = async () => {
    setError(null);
    setNoPasskey(false);
    setNeedsHttps(false);
    setBusy(true);
    try {
      const challenge = await showChallenge(loginId);
      if (!challenge.ok) {
        if (challenge.error === "passkeys-need-https") setNeedsHttps(true);
        else if (challenge.status === 409) setNoPasskey(true);
        else setError("Could not show the password. Try again.");
        return;
      }
      // Browsers offer passkeys only on HTTPS and localhost.
      if (!browserSupportsWebAuthn()) {
        setNeedsHttps(true);
        return;
      }
      let assertion;
      try {
        assertion = await startAuthentication({
          optionsJSON: challenge.data.options as unknown as Parameters<typeof startAuthentication>[0]["optionsJSON"],
        });
      } catch {
        // No matching passkey in this browser, or the prompt was cancelled.
        setNoPasskey(true);
        return;
      }
      const res = await showPassword(loginId, challenge.data.handle, assertion);
      if (!aliveRef.current) return;
      if (res.ok) setPassword(res.data.password);
      else if (res.status === 429) setError("Too many showings this hour. Try again later.");
      else if (res.status === 403) setError("That passkey check did not pass. Try again.");
      else setError("Could not show the password. Try again.");
    } finally {
      if (aliveRef.current) setBusy(false);
    }
  };

  const copy = async () => {
    if (password === null) return;
    try {
      await navigator.clipboard.writeText(password);
      setCopied(true);
    } catch {
      setError("Could not copy. Select the password instead.");
    }
  };

  return (
    <div style={{ display: "grid", gap: 8 }}>
      <div>
        <button type="button" onClick={() => void show()} disabled={busy || disabled} style={BUTTON}>
          Show password
        </button>
      </div>
      {password !== null && (
        <div role="status" aria-label="Password" style={{ display: "grid", gap: 6 }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <code
              data-testid="shown-password"
              style={{
                fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                fontSize: "1.05em",
                padding: "10px 12px",
                borderRadius: 12,
                background: "var(--surface-2)",
                color: "var(--ink)",
                overflowWrap: "anywhere",
                userSelect: "all",
              }}
            >
              {password}
            </code>
            <button type="button" onClick={() => void copy()} style={BUTTON}>
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
          <p style={NOTE}>{`Hides in ${SHOW_SECONDS} s · this showing is logged`}</p>
        </div>
      )}
      {noPasskey && (
        <p role="note" style={NOTE}>
          {NO_PASSKEY_NOTE}{" "}
          <a href="/passkeys" style={{ color: "var(--accent)" }}>
            add a passkey here
          </a>
        </p>
      )}
      {needsHttps && <p role="note" style={NOTE}>{NEEDS_HTTPS_NOTE}</p>}
      {error && <p role="alert" style={ERROR}>{error}</p>}
    </div>
  );
}
