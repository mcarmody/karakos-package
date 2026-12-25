"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import SegmentedControl from "./components/SegmentedControl";
import Sheet from "./components/Sheet";
import { saveBody, savedLine, sharedLabel, siteFromUrl, siteName } from "./lib/logins";
import { createLogin, patchLogin } from "./lib/loginsClient";
import { BUTTON, DISABLED, ERROR, FIELD, FIELD_LABEL, NOTE, PRIMARY } from "./fieldStyles";
import TryPanel from "./TryPanel";

/** The login ask a save from /logins/save/<askId> answers. */
export interface SaveAsk {
  id: string;
  siteName: string;
  errandTitle: string;
}

export interface SaveSheetProps {
  me: string;
  /** The accounts that can own a login. With one, there is no owner to pick. */
  accounts: string[];
  /** Whether the browser service answers. Without it there is no "Save and try it". */
  browser: boolean;
  /** Pre-fill from the deep link (/logins/new, or the ask). `for` is a hint: only "both" changes the default. */
  initial: { url: string; for: string; account?: string } | null;
  /** Set on /logins/save/<askId>: a context strip, a header Save, and the ask closes with the save. */
  ask?: SaveAsk | null;
  onClose: () => void;
  onSaved: () => void;
  /** Called when "Save and try it" has saved, while the sheet stays open for the Try. */
  onCreated?: () => void;
}

/**
 * The Save a login sheet. The password is held in the field only until the
 * request is made; then it leaves component state. On a 409 the same value is
 * kept in a ref, for the one "Replace password" call, and dropped after it.
 * Nothing here logs, and no response body reaches the DOM.
 */
export default function SaveSheet({ me, accounts, browser, initial, ask = null, onClose, onSaved, onCreated }: SaveSheetProps) {
  const [forValue, setForValue] = useState<"me" | "both">(initial?.for === "both" && accounts.length > 1 ? "both" : "me");
  const [url, setUrl] = useState(initial?.url ?? "");
  const [username, setUsername] = useState(initial?.account ?? "");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exists, setExists] = useState<{ id: string } | null>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const heldPassword = useRef<string | null>(null);
  const [trying, setTrying] = useState<{ id: string; name: string } | null>(null);

  const site = siteFromUrl(url);
  const canSave = site !== null && username.trim().length > 0 && password.length > 0 && !busy;

  // Sheet is a stable-close consumer: the parent re-renders after the sheet opens (the list reloads), and a new onClose
  // would make Sheet's focus effect run again and pull focus back to the dialog. The ref keeps one identity.
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const close = useCallback(() => closeRef.current(), []);

  // A deep link with a page address opens with the password field focused. Sheet moves focus to its dialog as it opens;
  // wait for that focusin, then move focus to the password field. Ordered by Sheet's own focus, not by a timer.
  useEffect(() => {
    if (!initial?.url) return;
    let timer: number | undefined;
    const onFocusIn = (e: FocusEvent) => {
      if (e.target !== passwordRef.current?.closest('[role="dialog"]')) return;
      document.removeEventListener("focusin", onFocusIn);
      timer = window.setTimeout(() => passwordRef.current?.focus(), 0);
    };
    document.addEventListener("focusin", onFocusIn);
    return () => {
      document.removeEventListener("focusin", onFocusIn);
      window.clearTimeout(timer);
    };
  }, [initial?.url]);

  const save = async (thenTry = false) => {
    if (!canSave) return;
    const pw = password;
    setPassword("");
    heldPassword.current = pw;
    setBusy(true);
    setError(null);
    // ask_id closes the ask on the server once the login is stored; the save never waits on it.
    const res = await createLogin({
      ...saveBody({ for: forValue, url, username: username.trim(), password: pw, me }),
      ...(ask ? { ask_id: ask.id } : {}),
    });
    setBusy(false);
    if (res.ok) {
      heldPassword.current = null;
      if (thenTry) {
        setTrying({ id: res.data.login.id, name: siteName(res.data.login) });
        onCreated?.();
        return;
      }
      onSaved();
      return;
    }
    if (res.status === 409) {
      setExists({ id: res.id ?? "" });
      return;
    }
    heldPassword.current = null;
    setError(res.status === 400 && res.reason === "login_url" ? "That did not look right. Check the page address." : "Could not save. Try again.");
  };

  const replace = async () => {
    const pw = heldPassword.current;
    heldPassword.current = null;
    if (!exists || !pw) {
      setExists(null);
      setError("Could not save. Try again.");
      return;
    }
    setBusy(true);
    const res = await patchLogin(exists.id, ask ? { password: pw, ask_id: ask.id } : { password: pw });
    setBusy(false);
    if (res.ok) {
      setExists(null);
      onSaved();
      return;
    }
    setExists(null);
    setError("Could not save. Try again.");
  };

  const cancelReplace = () => {
    heldPassword.current = null;
    setExists(null);
    passwordRef.current?.focus();
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    void save();
  };

  // A sheet opened from an ask pins Cancel and Save in its header. Save does what Save and try it does, when
  // there is a browser to try with.
  const header = ask ? (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, padding: "14px 16px 4px" }}>
      <button type="button" onClick={onClose} style={{ ...BUTTON, border: 0, background: "transparent", color: "var(--accent)", minWidth: 44 }}>
        Cancel
      </button>
      <span style={{ fontWeight: 600, color: "var(--ink)" }}>Save a login</span>
      {trying ? (
        <button type="button" onClick={onSaved} style={{ ...PRIMARY, minWidth: 44 }}>
          Done
        </button>
      ) : (
        <button type="button" onClick={() => void save(browser)} disabled={!canSave} style={{ ...PRIMARY, minWidth: 44, ...(canSave ? {} : DISABLED) }}>
          Save
        </button>
      )}
    </div>
  ) : undefined;

  return (
    <Sheet
      open
      size="full"
      label="Save a login"
      onClose={close}
      header={header}
    >
      <form onSubmit={onSubmit} style={{ display: "grid", gap: 14, paddingTop: 8 }}>
        {ask ? (
          <div
            data-testid="ask-context"
            style={{ display: "grid", gap: 2, padding: "10px 12px", borderRadius: 12, border: "1px solid var(--line)", background: "var(--surface-2)" }}
          >
            <span style={{ fontWeight: 600, color: "var(--ink)", overflowWrap: "anywhere" }}>{ask.siteName}</span>
            {ask.errandTitle && <span style={NOTE}>{`An agent is working on: ${ask.errandTitle}`}</span>}
          </div>
        ) : (
          <h2 style={{ margin: 0, fontFamily: "var(--font-home-serif)", fontSize: "1.3em" }}>Save a login</h2>
        )}

        {accounts.length > 1 && (
          <div role="group" aria-label="For" style={{ display: "grid", gap: 6 }}>
            <span style={{ fontSize: "0.9em", color: "var(--ink-2)" }}>For</span>
            <SegmentedControl
              label="For"
              value={forValue}
              onChange={(v) => setForValue(v === "both" ? "both" : "me")}
              options={[
                { value: "me", label: "Just me" },
                { value: "both", label: sharedLabel(accounts) },
              ]}
            />
          </div>
        )}

        <label style={FIELD_LABEL}>
          Sign-in page
          <input
            type="url"
            inputMode="url"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            placeholder="https://"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            style={FIELD}
          />
        </label>
        {site && <p style={NOTE}>{`Saved as ${site.siteKey}`}</p>}

        <label style={FIELD_LABEL}>
          Email or username
          <input
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            style={FIELD}
          />
        </label>

        <label style={FIELD_LABEL}>
          Password
          <input
            ref={passwordRef}
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            style={FIELD}
          />
        </label>
        <p style={NOTE}>Agents fill this in. They never see it.</p>

        {exists && (
          <div role="alert" style={{ display: "grid", gap: 10, padding: 12, borderRadius: 12, border: "1px solid var(--line)", background: "var(--surface)" }}>
            <p style={{ margin: 0, color: "var(--ink)" }}>You already have this login. Replace its password?</p>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button type="button" onClick={() => void replace()} disabled={busy} style={PRIMARY}>
                Replace password
              </button>
              <button type="button" onClick={cancelReplace} style={BUTTON}>
                Cancel
              </button>
            </div>
          </div>
        )}
        {error && <p role="alert" style={ERROR}>{error}</p>}

        {/* The Sheet's footer is only drawn for the auto size, so the actions sit at the end of the form. */}
        {trying ? (
          <div style={{ display: "grid", gap: 8, paddingTop: 8 }}>
            <TryPanel
              key={trying.id}
              loginId={trying.id}
              name={trying.name}
              signedInLine={ask ? savedLine(ask.errandTitle) : undefined}
              onDone={() => onCreated?.()}
            />
            <div style={{ display: "flex", justifyContent: "flex-end" }}>
              <button type="button" onClick={onSaved} style={PRIMARY}>
                Done
              </button>
            </div>
          </div>
        ) : (
          <div style={{ display: "grid", gap: 8, paddingTop: 8 }}>
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", flexWrap: "wrap" }}>
              <button type="submit" disabled={!canSave} style={{ ...(browser ? BUTTON : PRIMARY), ...(canSave ? {} : DISABLED) }}>
                {browser ? "Just save" : "Save"}
              </button>
              {browser && (
                <button type="button" onClick={() => void save(true)} disabled={!canSave} style={{ ...PRIMARY, ...(canSave ? {} : DISABLED) }}>
                  Save and try it
                </button>
              )}
            </div>
          </div>
        )}
      </form>
    </Sheet>
  );
}
