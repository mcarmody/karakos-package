"use client";

import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import SegmentedControl from "./components/SegmentedControl";
import Sheet from "./components/Sheet";
import {
  deleteConsequence,
  eventLine,
  isUse,
  monogram,
  needsLine,
  needsYou,
  ownerChangeWarning,
  ownerColour,
  ownerLabel,
  sharedLabel,
  siteName,
  statusTone,
  toneColor,
  useLine,
  whenLabel,
  type Login,
  type LoginEvent,
} from "./lib/logins";
import { deleteLogin, getEvents, patchLogin } from "./lib/loginsClient";
import { BUTTON, DANGER, DISABLED, ERROR, FIELD, FIELD_LABEL, NOTE, PRIMARY } from "./fieldStyles";
import ShowPassword from "./ShowPassword";
import TryPanel from "./TryPanel";

export const SKIP_NOTE = "Skipping an errand is not available yet.";
export const SHOW_NOTE = "Show asks for your passkey first.";
export const FILL_NOTE = `Try signs in once with the saved login. ${SHOW_NOTE}`;
const DAY = 86400;

export interface LoginDetailProps {
  login: Login;
  /** The login ask this page was opened from; a retry or a password save resolves it. */
  askId?: string | null;
  me: string;
  /** The accounts that can own a login. With one, there is no owner to pick. */
  accounts: string[];
  /** Whether the browser service answers. Without it nothing offers to try the login. */
  browser: boolean;
  onChanged: () => void;
  onDeleted: () => void;
}

const SECTION: CSSProperties = { display: "grid", gap: 10, padding: "16px 0", borderTop: "1px solid var(--line)" };
const H3: CSSProperties = { margin: 0, fontSize: "1em", fontWeight: 600, color: "var(--ink)" };

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} style={SECTION}>
      <h3 style={H3}>{title}</h3>
      {children}
    </section>
  );
}

const forLine = (owner: Login["owner"], accounts: string[]) =>
  `For ${owner === "shared" ? sharedLabel(accounts).toLowerCase() : ownerLabel(owner, accounts)}`;

/** One login in full: its status, the actions a pause needs, the editable details, the password, agents, owner, activity and delete. */
export default function LoginDetail({ login, askId = null, me, accounts, browser, onChanged, onDeleted }: LoginDetailProps) {
  const [events, setEvents] = useState<LoginEvent[] | null>(null);
  const [label, setLabel] = useState(login.label);
  const [loginUrl, setLoginUrl] = useState(login.login_url);
  const [username, setUsername] = useState(login.username);
  const [newPassword, setNewPassword] = useState("");
  const [replacement, setReplacement] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ownerTarget, setOwnerTarget] = useState<"me" | "both" | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  // Each Try mounts a TryPanel under a new key; 0 means none has run.
  const [tryKey, setTryKey] = useState(0);

  const name = siteName(login);
  const paused = needsYou(login);
  const now = new Date();

  useEffect(() => {
    setLabel(login.label);
    setLoginUrl(login.login_url);
    setUsername(login.username);
    setError(null);
    setNewPassword("");
    setReplacement("");
    setOwnerTarget(null);
    setConfirmDelete(false);
  }, [login.id, login.updated_at, login.label, login.login_url, login.username]);

  useEffect(() => {
    setTryKey(0);
  }, [login.id]);

  useEffect(() => {
    let alive = true;
    setEvents(null);
    void getEvents(login.id).then((res) => {
      if (alive) setEvents(res.ok ? res.data.events : []);
    });
    return () => {
      alive = false;
    };
  }, [login.id, login.updated_at]);

  const run = async (fn: () => Promise<{ ok: boolean; status?: number; reason?: string }>, onFail: (status: number | undefined, reason?: string) => string) => {
    setBusy(true);
    setError(null);
    const res = await fn();
    setBusy(false);
    if (res.ok) {
      onChanged();
      return true;
    }
    setError(onFail(res.status, res.reason));
    return false;
  };

  const saveDetails = () => {
    const changes: Record<string, unknown> = {};
    if (label.trim() !== login.label) changes.label = label.trim();
    if (loginUrl.trim() !== login.login_url) changes.login_url = loginUrl.trim();
    if (username.trim() !== login.username) changes.username = username.trim();
    if (Object.keys(changes).length === 0) return;
    void run(
      () => patchLogin(login.id, changes),
      (status, reason) => {
        if (status === 409) return "You already have a login for that site and account.";
        if (status === 400 && reason === "login_url") return "That did not look right. Check the page address.";
        return "Could not save. Try again.";
      }
    );
  };

  const replacePassword = () => {
    const pw = replacement;
    setReplacement("");
    if (!pw) return;
    void run(() => patchLogin(login.id, askId ? { password: pw, ask_id: askId } : { password: pw }), () => "Could not save. Try again.");
  };

  // "It's right, try again" is a Try: the route clears the pause itself.
  const tryNow = () => setTryKey((k) => k + 1);

  const saveAndTry = async () => {
    const pw = newPassword;
    setNewPassword("");
    if (!pw) return;
    const ok = await run(() => patchLogin(login.id, askId ? { password: pw, ask_id: askId } : { password: pw }), () => "Could not save. Try again.");
    if (ok && browser) tryNow();
  };

  const unpause = () => void run(() => patchLogin(login.id, askId ? { paused: false, ask_id: askId } : { paused: false }), () => "Could not save. Try again.");

  const toggleAgents = () =>
    void run(() => patchLogin(login.id, { agent_use: !login.agent_use }), () => "Could not save. Try again.");

  const chooseOwner = (value: string) => {
    if (value === "both") {
      if (login.owner !== "shared") void run(() => patchLogin(login.id, { owner: "shared" }), () => "Could not save. Try again.");
      return;
    }
    if (login.owner === "shared") setOwnerTarget("me");
  };

  const changeOwnerToMe = async () => {
    setOwnerTarget(null);
    void run(() => patchLogin(login.id, { owner: me }), () => "Could not save. Try again.");
  };

  const doDelete = async () => {
    setConfirmDelete(false);
    setBusy(true);
    const res = await deleteLogin(login.id);
    setBusy(false);
    if (res.ok) onDeleted();
    else setError("Could not delete. Try again.");
  };

  const fills30 = (events ?? []).filter((e) => isUse(e) && e.ts >= now.getTime() / 1000 - 30 * DAY).length;
  const capped = (events ?? []).length >= 50;
  const warning = ownerTarget ? ownerChangeWarning(login.owner, ownerTarget === "me" ? me : "shared", me, accounts) : null;
  const status = paused ? needsLine(login) : useLine(login, now);
  const tone = paused ? "bad" : statusTone(login.last_event?.state ?? null);
  const pausedLocked = login.paused_reason === "locked";
  const pausedRejected = login.paused_reason === "rejected";

  return (
    <article aria-busy={busy} style={{ display: "grid", gap: 4 }}>
      <header style={{ display: "flex", gap: 12, alignItems: "center" }}>
        <span
          aria-hidden="true"
          style={{
            width: 48, height: 48, borderRadius: 12, display: "inline-flex", alignItems: "center", justifyContent: "center",
            background: "var(--surface-2)", boxShadow: `inset 3px 0 0 ${ownerColour(login.owner, accounts)}`,
            fontWeight: 600,
          }}
        >
          {monogram(name)}
        </span>
        <div style={{ minWidth: 0 }}>
          <h2 style={{ margin: 0, fontFamily: "var(--font-home-serif)", fontSize: "1.4em", overflowWrap: "anywhere" }}>{name}</h2>
          <p style={NOTE}>{forLine(login.owner, accounts)}</p>
        </div>
      </header>

      <p style={{ margin: "8px 0 0", color: toneColor(tone), overflowWrap: "anywhere" }}>{status}</p>

      {tryKey > 0 && (
        <TryPanel key={`${login.id}-${tryKey}`} loginId={login.id} askId={askId} name={name} onDone={onChanged} />
      )}

      {paused && pausedRejected && (
        <Section title="Needs you">
          <label style={FIELD_LABEL}>
            New password
            <input type="password" autoComplete="current-password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} style={FIELD} />
          </label>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              onClick={() => void saveAndTry()}
              disabled={busy || newPassword.length === 0}
              style={{ ...PRIMARY, ...(busy || newPassword.length === 0 ? DISABLED : {}) }}
            >
              {browser ? "Save and try it" : "Save password"}
            </button>
            <button type="button" onClick={browser ? tryNow : unpause} disabled={busy} style={BUTTON}>
              It&apos;s right, try again
            </button>
            <button type="button" disabled aria-disabled="true" style={{ ...BUTTON, ...DISABLED }}>
              Skip this errand
            </button>
          </div>
          <p style={NOTE}>{SKIP_NOTE}</p>
        </Section>
      )}
      {paused && pausedLocked && (
        <Section title="Needs you">
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <a href={login.login_url} target="_blank" rel="noopener noreferrer" style={{ ...BUTTON, display: "inline-flex", alignItems: "center", textDecoration: "none" }}>
              {`Open ${name}`}
            </a>
            <button type="button" onClick={unpause} disabled={busy} style={BUTTON}>
              Try again
            </button>
          </div>
        </Section>
      )}

      <Section title="Details">
        <label style={FIELD_LABEL}>
          Name
          <input value={label} onChange={(e) => setLabel(e.target.value)} style={FIELD} />
        </label>
        <label style={FIELD_LABEL}>
          Sign-in page
          <input type="url" inputMode="url" autoCapitalize="none" autoCorrect="off" spellCheck={false} value={loginUrl} onChange={(e) => setLoginUrl(e.target.value)} style={FIELD} />
        </label>
        <label style={FIELD_LABEL}>
          Account
          <input autoComplete="username" autoCapitalize="none" autoCorrect="off" spellCheck={false} value={username} onChange={(e) => setUsername(e.target.value)} style={FIELD} />
        </label>
        <div>
          <button type="button" onClick={saveDetails} disabled={busy} style={PRIMARY}>
            Save changes
          </button>
        </div>
      </Section>

      <Section title="Password">
        <label style={FIELD_LABEL}>
          Replace password
          <input type="password" autoComplete="current-password" value={replacement} onChange={(e) => setReplacement(e.target.value)} style={FIELD} />
        </label>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button type="button" onClick={replacePassword} disabled={busy || replacement.length === 0} style={BUTTON}>
            Replace password
          </button>
          {browser && (
            <button type="button" onClick={tryNow} disabled={busy} style={BUTTON}>
              Try it
            </button>
          )}
        </div>
        <ShowPassword loginId={login.id} disabled={busy} />
        <p style={NOTE}>{browser ? FILL_NOTE : SHOW_NOTE}</p>
      </Section>

      <Section title="Agents">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, minHeight: 44 }}>
          <span id={`agents-${login.id}`}>Agents may use this login</span>
          <button
            type="button"
            role="switch"
            aria-checked={login.agent_use}
            aria-labelledby={`agents-${login.id}`}
            onClick={toggleAgents}
            disabled={busy}
            style={{ position: "relative", width: 51, height: 44, flex: "none", padding: 0, border: 0, background: "transparent", cursor: "pointer" }}
          >
            <span
              aria-hidden="true"
              style={{
                position: "absolute", top: 6.5, left: 0, width: 51, height: 31, borderRadius: 999,
                background: login.agent_use ? "var(--good)" : "var(--surface-2)",
              }}
            >
              <span
                style={{
                  position: "absolute", top: 2, left: login.agent_use ? 22 : 2, width: 27, height: 27, borderRadius: 999, background: "var(--surface)",
                  transition: "left 0.15s",
                }}
              />
            </span>
          </button>
        </div>
        {!login.agent_use && <p style={NOTE}>Errands that need this login will stop and ask you.</p>}
      </Section>

      {accounts.length > 1 && (
        <Section title="Who can use it">
          <SegmentedControl
            label="Who can use it"
            value={login.owner === "shared" ? "both" : "me"}
            onChange={chooseOwner}
            options={[
              { value: "me", label: "Just me" },
              { value: "both", label: sharedLabel(accounts) },
            ]}
          />
        </Section>
      )}

      <Section title="Activity">
        {events === null ? (
          <p style={NOTE}>Loading…</p>
        ) : events.length === 0 ? (
          <p style={NOTE}>Nothing yet</p>
        ) : (
          <ol style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 8 }}>
            {events.map((e) => (
              <li key={e.id} style={{ display: "grid", gap: 2 }}>
                <time dateTime={new Date(e.ts * 1000).toISOString()} style={{ fontSize: "0.85em", color: "var(--ink-2)" }}>
                  {whenLabel(e.ts, now)}
                </time>
                <span style={{ overflowWrap: "anywhere" }}>{eventLine(e)}</span>
              </li>
            ))}
          </ol>
        )}
      </Section>

      <div style={{ ...SECTION, paddingBottom: 8 }}>
        <div>
          <button type="button" onClick={() => setConfirmDelete(true)} disabled={busy} style={{ ...BUTTON, border: 0, background: "transparent", color: "var(--bad-text)", padding: "0 4px" }}>
            Delete login
          </button>
        </div>
      </div>

      {error && <p role="alert" style={ERROR}>{error}</p>}

      {ownerTarget && (
        <Sheet
          open
          size="auto"
          label="Change who can use it"
          onClose={() => setOwnerTarget(null)}
          footer={
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", paddingTop: 8 }}>
              <button type="button" onClick={() => setOwnerTarget(null)} style={BUTTON}>
                Cancel
              </button>
              <button type="button" onClick={() => void changeOwnerToMe()} style={PRIMARY}>
                Change
              </button>
            </div>
          }
        >
          <p style={{ margin: "8px 0", color: "var(--ink)" }}>{warning}</p>
        </Sheet>
      )}

      {confirmDelete && (
        <Sheet
          open
          size="auto"
          label={`Delete ${name}`}
          onClose={() => setConfirmDelete(false)}
          footer={
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", paddingTop: 8 }}>
              <button type="button" onClick={() => setConfirmDelete(false)} style={BUTTON}>
                Keep
              </button>
              <button type="button" onClick={() => void doDelete()} style={DANGER}>
                Delete
              </button>
            </div>
          }
        >
          <p style={{ margin: "8px 0", color: "var(--ink)" }}>{deleteConsequence(name, fills30, capped)}</p>
        </Sheet>
      )}
    </article>
  );
}
