"use client";

import { useCallback, useEffect, useMemo, useState, type CSSProperties } from "react";
import BackLink from "./components/BackLink";
import { Group, pageH1, Row, SectionLabel } from "./components/parts";
import {
  groupLogins,
  loginsSubline,
  needsLine,
  ownerLabel,
  REQUEST_HINT,
  retryTarget,
  savedState,
  sharedLabel,
  siteName,
  statusTone,
  unrequestedNeeds,
  useLine,
  type AskLanding,
  type Login,
  type LoginRequest,
  type Tone,
} from "./lib/logins";
import { getAskLanding, getLogins, getMe, getRequests, type Me } from "./lib/loginsClient";
import AskLate from "./AskLate";
import { BUTTON } from "./fieldStyles";
import LoginDetail from "./LoginDetail";
import LoginRow from "./LoginRow";
import RequestRow from "./RequestRow";
import SaveSheet from "./SaveSheet";

export interface InitialSave {
  url: string;
  site: string;
  for: string;
}

export interface LoginsScreenProps {
  /** From /logins/new: the Save sheet opens pre-filled. */
  initialSave?: InitialSave | null;
  /** From /logins/<loginId>: that login is the one shown. */
  initialSelectedId?: string | null;
  /** From /logins/<loginId>?ask=<askId>: the open login's retry and password saves resolve that ask. */
  initialAskId?: string | null;
  /** From /logins/save/<askId>: the Save sheet opens from the ask, or a late-link note shows. */
  askId?: string | null;
}

const LIST_PATH = "/logins";

/** Move the address bar without a navigation, so the list stays loaded. Next keeps its router in step. */
function setPath(path: string, mode: "push" | "replace"): void {
  if (typeof window === "undefined" || window.location.pathname === path) return;
  if (mode === "push") window.history.pushState(null, "", path);
  else window.history.replaceState(null, "", path);
}

const WIDE = "(min-width: 1000px)";

function useWide(): boolean {
  const [wide, setWide] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia(WIDE);
    const on = () => setWide(mq.matches);
    on();
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return wide;
}

const PLACEHOLDER: CSSProperties = { height: 56, borderRadius: 8, background: "var(--surface-2)" };

/** The Add pill: a soft accent pill. */
const SOFT_PILL: CSSProperties = {
  minHeight: 44,
  minWidth: 44,
  padding: "0 16px",
  borderRadius: 999,
  border: "1px solid var(--accent)",
  background: "var(--accent-soft)",
  color: "var(--accent)",
  font: "inherit",
  fontWeight: 600,
  cursor: "pointer",
};

const HINT: CSSProperties = { margin: 0, display: "flex", alignItems: "flex-start", gap: 10, fontSize: 13, color: "var(--ink-2)" };

/** The Logins page: the list of saved logins and, beside or in place of it, one login's detail. Reads only through lib/loginsClient. */
export default function LoginsScreen({ initialSave = null, initialSelectedId = null, initialAskId = null, askId = null }: LoginsScreenProps) {
  const wide = useWide();
  const [who, setWho] = useState<Me | null>(null);
  const [logins, setLogins] = useState<Login[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(initialSelectedId);
  const [saveOpen, setSaveOpen] = useState(initialSave !== null);
  // The link's ask: undefined while it is read, then what it found.
  const [landing, setLanding] = useState<AskLanding | undefined>(undefined);
  // Once the sheet has closed, or the ask went to a login's retry, a later Add opens a blank sheet.
  const [askUsed, setAskUsed] = useState(false);
  // The login a rejected or locked ask is about, and that ask.
  const [retry, setRetry] = useState<{ loginId: string; askId: string } | null>(null);
  // The requests that wait on the person. Null when the read failed: then the page shows no requests and no count.
  const [requests, setRequests] = useState<LoginRequest[] | null>(null);

  useEffect(() => {
    if (!askId) return;
    let alive = true;
    void getAskLanding(askId).then((res) => {
      if (!alive) return;
      // An unanswered read is the same as nothing waiting: the link never lands on an error page.
      const found: AskLanding = res.ok ? res.data : { state: "gone" };
      setLanding(found);
      const target = retryTarget(found);
      if (target) {
        // An ask links here for a rejected or locked login: open that login with the ask in hand.
        setRetry(target);
        setAskUsed(true);
        setSelectedId(target.loginId);
        setPath(`${LIST_PATH}/${target.loginId}?ask=${encodeURIComponent(target.askId)}`, "replace");
      } else if (found.state === "pending") setSaveOpen(true);
    });
    return () => {
      alive = false;
    };
  }, [askId]);

  const pendingAsk = landing?.state === "pending" && !askUsed ? landing.ask : null;
  const late = landing && landing.state !== "pending" ? landing : null;
  const openLogin = (id: string | null) => {
    setSelectedId(id);
    setPath(id ? `${LIST_PATH}/${id}` : LIST_PATH, "push");
  };
  // Closing the sheet leaves the list, so Back never lands on a blank page. The list reads again: the request is spent.
  const closeSave = () => {
    setSaveOpen(false);
    if (askId) setAskUsed(true);
    if (askId || initialSave) setPath(LIST_PATH, "replace");
    void load();
  };

  const load = useCallback(async () => {
    const [self, list, reqs] = await Promise.all([getMe(), getLogins(), getRequests()]);
    if (!self.ok || !list.ok) {
      setFailed(true);
      return;
    }
    setFailed(false);
    setWho(self.data);
    setLogins(list.data.logins);
    setRequests(reqs.ok && Array.isArray(reqs.data.requests) ? reqs.data.requests : null);
  }, []);

  useEffect(() => {
    void load();
    const onFocus = () => void load();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [load]);

  const now = useMemo(() => new Date(), [logins]);
  const all = logins ?? [];
  const { needs, rest } = groupLogins(all);
  const requestList = requests ?? [];
  // A paused login with an open request is listed under the request only (display only: `all` keeps every login).
  const needsRows = unrequestedNeeds(needs, requests);
  const me = who?.principal ?? null;
  const accounts = who?.accounts ?? [];
  const browser = who?.browser ?? false;

  const count = new Map<string, number>();
  for (const l of all) count.set(l.site_key, (count.get(l.site_key) ?? 0) + 1);

  const rowFor = (l: Login, inNeeds: boolean) => {
    const fix = l.paused ? needsLine(l) : "";
    const line = inNeeds ? needsLine(l) : fix || useLine(l, now);
    const tone: Tone = inNeeds ? "bad" : fix ? "info" : statusTone(l.last_event?.state ?? null);
    const tag = (count.get(l.site_key) ?? 0) > 1 ? ownerLabel(l.owner, accounts) : null;
    return (
      <LoginRow
        login={l}
        line={line}
        tone={tone}
        tag={tag}
        accounts={accounts}
        selected={activeId === l.id}
        onOpen={() => openLogin(l.id)}
      />
    );
  };

  // A saved row: one line of the site, the owner under it, and the state at the right.
  const savedRowFor = (l: Login, first: boolean) => {
    const name = siteName(l);
    const owner = ownerLabel(l.owner, accounts);
    const state = savedState(l, now);
    return (
      <Row
        title={name}
        sub={owner}
        value={state}
        first={first}
        current={activeId === l.id}
        ariaLabel={`${name}, ${owner}, ${state}`}
        onTap={() => openLogin(l.id)}
      />
    );
  };

  const wideDefault = wide && selectedId === null ? all[0]?.id ?? null : selectedId;
  const activeId = wide ? wideDefault : selectedId;
  const active = all.find((l) => l.id === activeId) ?? null;
  const narrowDetail = !wide && active !== null;
  const loaded = logins !== null;
  const addDisabled = me === null;
  // The sub-line counts what the page lists as needing the person: the requests, and any paused login still under
  // "Needs you". Without the requests (a failed read), it reads saved only.
  const subline = requests === null ? `${rest.length} saved` : loginsSubline(requestList.length + needsRows.length, rest.length);

  const addButton = (
    <button type="button" disabled={addDisabled} onClick={() => setSaveOpen(true)} style={{ ...SOFT_PILL, ...(addDisabled ? { opacity: 0.55 } : {}) }}>
      + Add
    </button>
  );

  return (
    <div style={{ display: "grid", gap: 16, minWidth: 0 }}>
      {narrowDetail ? (
        <button
          type="button"
          onClick={() => openLogin(null)}
          aria-label="Back to Logins"
          style={{ ...BUTTON, justifySelf: "start", border: 0, background: "transparent", color: "var(--accent)", padding: "0 4px", minHeight: 44 }}
        >
          ‹ Logins
        </button>
      ) : (
        <div style={{ display: "grid", gap: 8 }}>
          <BackLink href="/settings" label="Settings" />
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
            <div style={{ minWidth: 0 }}>
              <h1 style={pageH1}>Logins</h1>
              {loaded && <p>{subline}</p>}
            </div>
            {addButton}
          </div>
        </div>
      )}

      {late && <AskLate landing={late} />}

      <div
        style={{
          display: "grid",
          gridTemplateColumns: wide ? "minmax(0, 400px) minmax(0, 720px)" : "minmax(0, 1fr)",
          gap: 24,
          alignItems: "start",
        }}
      >
        {(wide || !narrowDetail) && (
          <div style={{ minWidth: 0 }}>
            {failed ? (
              <div role="alert" style={{ display: "grid", gap: 10, justifyItems: "start" }}>
                <p style={{ color: "var(--ink)" }}>The dashboard did not answer. Try again.</p>
                <button type="button" onClick={() => void load()} style={BUTTON}>
                  Retry
                </button>
              </div>
            ) : !loaded ? (
              <div aria-busy="true" aria-label="Loading logins" style={{ display: "grid", gap: 8 }}>
                <div style={PLACEHOLDER} />
                <div style={PLACEHOLDER} />
                <div style={PLACEHOLDER} />
              </div>
            ) : all.length === 0 && requestList.length === 0 ? (
              <div style={{ display: "grid", gap: 10 }}>
                <h2 style={{ margin: 0, fontFamily: "var(--font-home-serif)", fontSize: "1.2em" }}>Nothing saved yet</h2>
                <p>Save a sign-in once. Agents fill it in when an errand needs it, and never see the password.</p>
                <div>{addButton}</div>
              </div>
            ) : (
              <div style={{ display: "grid", gap: 16 }}>
                {requestList.length > 0 && (
                  <section aria-label="Waiting on you" style={{ display: "grid", gap: 8 }}>
                    <SectionLabel>Waiting on you</SectionLabel>
                    <Group>
                      {requestList.map((r, i) => (
                        <RequestRow key={r.id} request={r} now={now} first={i === 0} bothLabel={sharedLabel(accounts)} />
                      ))}
                    </Group>
                    <p style={HINT}>
                      <svg aria-hidden="true" width={18} height={18} viewBox="0 0 24 24" fill="none" stroke="var(--ink-2)" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" style={{ flex: "none", marginTop: 1 }}>
                        <path d="M5 12h14M13 6l6 6-6 6" />
                      </svg>
                      <span>{REQUEST_HINT}</span>
                    </p>
                  </section>
                )}
                {needsRows.length > 0 && (
                  <section
                    aria-labelledby="logins-needs"
                    style={{ border: "1px solid var(--bad-text)", background: "var(--bad-soft)", borderRadius: 14, overflow: "hidden" }}
                  >
                    <h2 id="logins-needs" style={{ margin: 0, padding: "12px 16px 6px", fontSize: "1em", fontWeight: 600, color: "var(--ink)" }}>
                      Needs you · An agent is waiting
                    </h2>
                    <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
                      {needsRows.map((l) => (
                        <li key={l.id}>{rowFor(l, true)}</li>
                      ))}
                    </ul>
                  </section>
                )}
                {rest.length > 0 && (
                  <section aria-label="Saved" style={{ display: "grid", gap: 8 }}>
                    <SectionLabel>Saved</SectionLabel>
                    <Group>
                      <ul aria-label="Saved logins" style={{ listStyle: "none", margin: 0, padding: 0 }}>
                        {rest.map((l, i) => (
                          <li key={l.id}>{savedRowFor(l, i === 0)}</li>
                        ))}
                      </ul>
                    </Group>
                  </section>
                )}
              </div>
            )}
          </div>
        )}

        {active && (wide || narrowDetail) && (
          <div style={{ minWidth: 0, maxWidth: 720, width: "100%" }}>
            <LoginDetail
              key={active.id}
              login={active}
              askId={active.id === retry?.loginId ? retry.askId : active.id === initialSelectedId ? initialAskId : null}
              me={me ?? ""}
              accounts={accounts}
              browser={browser}
              onChanged={() => void load()}
              onDeleted={() => {
                openLogin(null);
                void load();
              }}
            />
          </div>
        )}
      </div>

      {saveOpen && me && (
        <SaveSheet
          me={me}
          accounts={accounts}
          browser={browser}
          initial={
            pendingAsk
              ? { url: pendingAsk.sign_in_url, for: pendingAsk.for, account: pendingAsk.account }
              : initialSave
                ? { url: initialSave.url, for: initialSave.for }
                : null
          }
          ask={pendingAsk ? { id: pendingAsk.id, siteName: pendingAsk.site_name, errandTitle: pendingAsk.errand_title } : null}
          onClose={closeSave}
          onCreated={() => void load()}
          onSaved={() => {
            closeSave();
            void load();
          }}
        />
      )}
    </div>
  );
}

