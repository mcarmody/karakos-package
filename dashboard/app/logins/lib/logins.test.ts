import { describe, expect, it } from "vitest";
import {
  loginsSubline,
  requestHref,
  requestRowView,
  retryTarget,
  savedState,
  unrequestedNeeds,
  REQUEST_HINT,
  type LoginRequest,
  deleteConsequence,
  eventLine,
  groupLogins,
  header,
  lateCopy,
  monogram,
  needsLine,
  needsYou,
  ownerChangeWarning,
  ownerColour,
  ownerLabel,
  sharedLabel,
  saveBody,
  savedLine,
  siteFromUrl,
  siteName,
  statusTone,
  stepLevel,
  tryResultLine,
  tryStepLines,
  toneColor,
  useLine,
  usesThisWeek,
  type Login,
  type LoginEvent,
} from "./logins";

const FIXTURE = "logins-fixture-7f3a";

function login(over: Partial<Login> = {}): Login {
  return {
    id: "aaaaaaaaaaaaaaaaaaaaaaaa",
    owner: "alex",
    site_key: "example-com",
    label: "Example",
    login_url: "https://www.example.com/login",
    origin: "https://www.example.com",
    extra_origins: [],
    username: "household",
    agent_use: true,
    paused: false,
    paused_reason: null,
    updated_at: 1,
    last_event: null,
    ...over,
  };
}

function event(over: Partial<LoginEvent> = {}): LoginEvent {
  return {
    id: "e1",
    login_id: "aaaaaaaaaaaaaaaaaaaaaaaa",
    kind: "fill",
    who: "agent",
    errand_title: null,
    state: "signed_in",
    step: null,
    ts: 1_000,
    ...over,
  };
}

const NOW = new Date("2026-12-05T20:00:00Z");

describe("siteName", () => {
  it("keeps a label the person chose", () => {
    expect(siteName(login({ label: "Example Club", site_key: "exampleclub-com" }))).toBe("Example Club");
  });

  it("title-cases the key when the label is only the key, without its TLD", () => {
    expect(siteName(login({ label: "exampleclub-com", site_key: "exampleclub-com" }))).toBe("Exampleclub");
    expect(siteName(login({ label: "portal-clubapp-com", site_key: "portal-clubapp-com" }))).toBe(
      "Portal clubapp"
    );
  });
});

describe("monogram", () => {
  it("takes the first letter of the first two words, upper case", () => {
    expect(monogram("example club")).toBe("EC");
    expect(monogram("Example")).toBe("E");
    expect(monogram("clinic portal north")).toBe("CP");
  });

  it("is ? for an empty name", () => {
    expect(monogram("   ")).toBe("?");
  });
});

describe("needsYou", () => {
  it("is true for a login paused rejected or locked", () => {
    expect(needsYou(login({ paused: true, paused_reason: "rejected" }))).toBe(true);
    expect(needsYou(login({ paused: true, paused_reason: "locked" }))).toBe(true);
  });

  it("is false for a form_not_found pause: that is not for the person to fix", () => {
    expect(needsYou(login({ paused: true, paused_reason: "form_not_found" }))).toBe(false);
  });

  it("is false when not paused", () => {
    expect(needsYou(login())).toBe(false);
  });
});

describe("needsLine", () => {
  it("says rejected, locked, and a waiting-on-fix line, and nothing else", () => {
    expect(needsLine(login({ label: "Example Club", paused: true, paused_reason: "rejected" }))).toBe(
      "Example Club rejected the saved password."
    );
    expect(needsLine(login({ label: "Utilities", paused: true, paused_reason: "locked" }))).toBe(
      "Utilities locked the account."
    );
    expect(needsLine(login({ paused: true, paused_reason: "form_not_found" }))).toBe("Waiting on a fix");
    expect(needsLine(login({ paused: true, paused_reason: "something_else" }))).toBe("");
    expect(needsLine(login())).toBe("");
  });

  it("never says Sign-in failed", () => {
    for (const reason of ["rejected", "locked", "form_not_found", "other"]) {
      expect(needsLine(login({ paused: true, paused_reason: reason }))).not.toMatch(/Sign-in failed/);
    }
  });
});

describe("groupLogins", () => {
  it("puts needs-you first in input order, then the rest by last use, never-used last, ties by name", () => {
    const a = login({ id: "a", label: "Alpha", last_event: { kind: "fill", state: "signed_in", ts: 100, principal_or_agent: "agent" } });
    const b = login({ id: "b", label: "Bravo", last_event: { kind: "fill", state: "signed_in", ts: 300, principal_or_agent: "agent" } });
    const c = login({ id: "c", label: "Charlie" });
    const d = login({ id: "d", label: "Delta" });
    const n1 = login({ id: "n1", label: "Zulu", paused: true, paused_reason: "rejected" });
    const n2 = login({ id: "n2", label: "Yankee", paused: true, paused_reason: "locked" });
    const fix = login({ id: "fix", label: "Fix", paused: true, paused_reason: "form_not_found" });

    const { needs, rest } = groupLogins([c, a, n1, b, fix, n2, d]);
    expect(needs.map((l) => l.id)).toEqual(["n1", "n2"]);
    expect(rest.map((l) => l.id)).toEqual(["b", "a", "c", "d", "fix"]);
  });
});

describe("useLine", () => {
  it("shows day, time, who and status for a use", () => {
    const ts = Math.floor(NOW.getTime() / 1000) - 2 * 86400;
    const l = login({ last_event: { kind: "fill", state: "signed_in", ts, principal_or_agent: "agent" } });
    const line = useLine(l, NOW);
    expect(line).toMatch(/^[A-Z][a-z]{2} \d{1,2}:\d{2} (AM|PM) · Agent · ✓ Signed in$/);
  });

  it("says Today when the day is today in the browser's time", () => {
    const ts = Math.floor(NOW.getTime() / 1000) - 3600;
    const line = useLine(login({ last_event: { kind: "try", state: "rejected", ts, principal_or_agent: "alex" } }), NOW);
    expect(line.startsWith("Today ")).toBe(true);
    expect(line).toContain("· Alex · ✕ Rejected");
  });

  it("reads Not used yet for no event or an event that is not a use", () => {
    expect(useLine(login(), NOW)).toBe("○ Not used yet");
    expect(useLine(login({ last_event: { kind: "create", state: null, ts: 1, principal_or_agent: "alex" } }), NOW)).toBe(
      "○ Not used yet"
    );
  });
});

describe("savedState", () => {
  const nowSec = Math.floor(NOW.getTime() / 1000);

  it("reads ✓ Signed in for a success within 24 hours", () => {
    const l = login({ last_event: { kind: "fill", state: "signed_in", ts: nowSec - 3 * 3600, principal_or_agent: "agent" } });
    expect(savedState(l, NOW)).toBe("✓ Signed in");
  });

  it("reads Used with the age once a success is older than 24 hours", () => {
    const l = login({ last_event: { kind: "fill", state: "signed_in", ts: nowSec - 25 * 3600, principal_or_agent: "agent" } });
    expect(savedState(l, NOW)).toBe("Used 1 d ago");
  });

  it("reads Used with the age for a last use that is not a success", () => {
    const l = login({ last_event: { kind: "try", state: "rejected", ts: nowSec - 2 * 86400, principal_or_agent: "alex" } });
    expect(savedState(l, NOW)).toBe("Used 2 d ago");
  });

  it("reads Never used for no event, and for an event that is not a use", () => {
    expect(savedState(login(), NOW)).toBe("Never used");
    expect(savedState(login({ last_event: { kind: "create", state: null, ts: nowSec - 60, principal_or_agent: "alex" } }), NOW)).toBe("Never used");
  });
});

describe("statusTone", () => {
  it("maps states to tones", () => {
    expect(statusTone("signed_in")).toBe("good");
    expect(statusTone("rejected")).toBe("bad");
    expect(statusTone("locked")).toBe("bad");
    expect(statusTone("wrong_site")).toBe("bad");
    expect(statusTone("needs_code")).toBe("info");
    expect(statusTone("unconfirmed")).toBe("info");
    expect(statusTone("timeout")).toBe("info");
    expect(statusTone("released")).toBe("plain");
    expect(statusTone(null)).toBe("plain");
  });

  it("uses the text colour tokens", () => {
    expect(toneColor("good")).toBe("var(--good-text)");
    expect(toneColor("bad")).toBe("var(--bad-text)");
    expect(toneColor("info")).toBe("var(--info-text)");
    expect(toneColor("plain")).toBe("var(--ink-2)");
  });
});

describe("usesThisWeek", () => {
  it("counts releases in the last seven days, not their results", () => {
    const now = Math.floor(NOW.getTime() / 1000);
    const events = [
      event({ state: "released", ts: now - 100 }),
      event({ state: "signed_in", ts: now - 90 }),
      event({ state: "released", ts: now - 6 * 86400 }),
      event({ state: "released", ts: now - 8 * 86400 }),
      event({ kind: "try", ts: now - 10 }),
    ];
    expect(usesThisWeek(events, NOW)).toBe(2);
  });
});

describe("header", () => {
  it("reads the count and uses", () => {
    expect(header(7, 9)).toBe("7 saved · 9 uses this week");
    expect(header(1, 1)).toBe("1 saved · 1 use this week");
    expect(header(3, null)).toBe("3 saved");
  });

  it("reads one saved and nothing saved", () => {
    expect(header(1, null)).toBe("1 saved");
    expect(header(0, 0)).toBe("Nothing saved yet");
  });
});

describe("eventLine", () => {
  it("says the kind, the person, and never a value", () => {
    expect(eventLine(event({ kind: "create", who: "alex" }))).toBe("Saved by Alex");
    expect(eventLine(event({ kind: "update", who: "sam", step: "password" }))).toBe(
      "Changed by Sam: password replaced"
    );
    expect(eventLine(event({ kind: "update", who: "alex", step: "label,login_url" }))).toBe(
      "Changed by Alex: label, login url"
    );
    expect(eventLine(event({ kind: "owner_change", who: "alex" }))).toBe("Owner changed by Alex");
    expect(eventLine(event({ kind: "fill", who: "agent", errand_title: "Pay the bill", state: "signed_in" }))).toBe(
      "Agent signed in for Pay the bill · ✓ Signed in"
    );
    expect(eventLine(event({ kind: "fill", who: "agent", state: "released" }))).toBe("Agent used it");
    expect(eventLine(event({ kind: "fill", who: "agent", errand_title: "Pay the bill", state: "rejected" }))).toBe(
      "Agent tried to sign in for Pay the bill · ✕ Rejected"
    );
    expect(eventLine(event({ kind: "release_refused", who: "agent", state: "wrong_site" }))).toBe(
      "Agent was refused: Wrong site, not filled"
    );
    expect(eventLine(event({ kind: "try", who: "agent" }))).toBe("Agent tried it");
    expect(eventLine(event({ kind: "show", who: "sam" }))).toBe("Shown to Sam");
    expect(eventLine(event({ kind: "delete", who: "alex" }))).toBe("Deleted by Alex");
  });

  it("never prints the fixture from a create event's step or state", () => {
    const line = eventLine(event({ kind: "create", who: "alex", step: FIXTURE, state: FIXTURE, errand_title: FIXTURE }));
    expect(line).not.toContain(FIXTURE);
  });
});

describe("deleteConsequence", () => {
  it("reads 0, 1, many and capped", () => {
    expect(deleteConsequence("Example Shop", 0, false)).toBe(
      "Errands that need Example Shop will stop and ask you. Not used this month."
    );
    expect(deleteConsequence("Example Shop", 1, false)).toBe(
      "Errands that need Example Shop will stop and ask you. Used once this month."
    );
    expect(deleteConsequence("Example Shop", 7, false)).toBe(
      "Errands that need Example Shop will stop and ask you. Used 7 times this month."
    );
    expect(deleteConsequence("Example Shop", 50, true)).toBe(
      "Errands that need Example Shop will stop and ask you. Used 50+ times this month."
    );
  });
});

describe("ownerChangeWarning", () => {
  const two = ["alex", "sam"];
  it("warns when a Both login becomes Just me, naming the other person", () => {
    expect(ownerChangeWarning("shared", "alex", "alex", two)).toBe("Sam's errands will stop using this login.");
    expect(ownerChangeWarning("shared", "sam", "sam", two)).toBe("Alex's errands will stop using this login.");
    expect(ownerChangeWarning("shared", "alex", "alex", [...two, "kim"])).toBe("Other people's errands will stop using this login.");
  });

  it("is null for any other change", () => {
    expect(ownerChangeWarning("alex", "shared", "alex", two)).toBeNull();
    expect(ownerChangeWarning("shared", "shared", "alex", two)).toBeNull();
    expect(ownerChangeWarning("shared", "alex", "alex", ["alex"])).toBeNull();
  });
});

describe("owners", () => {
  it("reads Both for two accounts and Everyone for more, and a name as a name", () => {
    expect(sharedLabel(["alex", "sam"])).toBe("Both");
    expect(sharedLabel(["alex", "sam", "kim"])).toBe("Everyone");
    expect(ownerLabel("sam", ["alex", "sam"])).toBe("Sam");
    expect(ownerLabel("shared", ["alex", "sam"])).toBe("Both");
  });

  it("gives each account a colour and shared its own", () => {
    expect(ownerColour("alex", ["alex", "sam"])).toBe("var(--owner-a)");
    expect(ownerColour("sam", ["alex", "sam"])).toBe("var(--owner-b)");
    expect(ownerColour("shared", ["alex", "sam"])).toBe("var(--owner-shared)");
  });
});

describe("siteFromUrl", () => {
  it("gives the same slug as the server", () => {
    expect(siteFromUrl("https://www.Example-Club.example.org/login?x=1")).toEqual({
      siteKey: "example-club-example-org",
      origin: "https://www.example-club.example.org",
    });
    expect(siteFromUrl("http://portal.clubapp.com")?.siteKey).toBe("portal-clubapp-com");
  });

  it("is null for a non-http page or an unparseable address", () => {
    expect(siteFromUrl("ftp://example.com")).toBeNull();
    expect(siteFromUrl("javascript:alert(1)")).toBeNull();
    expect(siteFromUrl("not a url")).toBeNull();
  });
});

describe("saveBody", () => {
  it("sends the caller as owner for Just me, shared for Both", () => {
    const base = { url: "https://example.com/login", username: "household", password: FIXTURE };
    expect(saveBody({ ...base, for: "me", me: "sam" })).toEqual({
      owner: "sam",
      login_url: "https://example.com/login",
      username: "household",
      password: FIXTURE,
    });
    expect(saveBody({ ...base, for: "both", me: "alex" })).toMatchObject({ owner: "shared" });
  });
});

describe("try progress and result lines", () => {
  it("reads the relay's step as opened, filled or waiting", () => {
    expect(stepLevel("")).toBe(0);
    expect(stepLevel(null)).toBe(0);
    expect(stepLevel("Opened the page")).toBe(1);
    expect(stepLevel("filled username and password")).toBe(2);
    expect(stepLevel("waiting for the site")).toBe(3);
  });

  it("shows ticks for what is done and a clock on the current step", () => {
    expect(tryStepLines("", "Example Shop")).toEqual(["◔ Opening the page"]);
    expect(tryStepLines("opened", "Example Shop")).toEqual(["✓ Opened the page", "◔ Filling in"]);
    expect(tryStepLines("filled", "Example Shop")).toEqual(["✓ Opened the page", "✓ Filled", "◔ Waiting for Example Shop"]);
    expect(tryStepLines("waiting", "Example Shop").join(" · ")).toBe("✓ Opened the page · ✓ Filled · ◔ Waiting for Example Shop");
  });

  it("ends every result in a sentence from the table, never 'Sign-in failed'", () => {
    expect(tryResultLine("signed_in", "Example Shop")).toBe("✓ Signed in. Saved.");
    expect(tryResultLine("timeout", "Example Shop")).toBe("Example Shop didn't answer");
    expect(tryResultLine("rejected", "Example Shop")).toBe("✕ Example Shop rejected the saved password.");
    expect(tryResultLine("locked", "Example Shop")).toBe("✕ Example Shop locked the account.");
    const states = "signed_in rejected locked needs_code timeout form_not_found unconfirmed no_login wrong_site paused not_for_agents browser_busy rate_limited".split(" ");
    for (const state of states) {
      const line = tryResultLine(state, "Example Shop");
      expect(line).not.toMatch(/sign-in failed/i);
      expect(line.length).toBeGreaterThan(0);
    }
    expect(tryResultLine("browser_busy", "Example Shop")).toBe("The browser is busy");
  });
});

describe("late-link copy", () => {
  it("says the other person saved it, and names the errand", () => {
    const at = Math.floor(new Date(2026, 11, 6, 21, 12).getTime() / 1000);
    const c = lateCopy({ state: "resolved", name: "Sam", site_name: "Example Club", errand_title: "the renewal", at, login_id: "x" });
    expect(c.title).toBe("✓ Sam saved it.");
    expect(c.line).toBe("Sam saved the Example Club login at 9:12 PM. The agent is back on the renewal.");
    expect(c.button).toBe("open");
  });

  it("says nothing is waiting, with Save it anyway", () => {
    expect(lateCopy({ state: "gone" })).toEqual({ title: "○ Nothing is waiting", line: "You can still save it for next time.", button: "anyway" });
  });

  it("says whose private login it is, with no button", () => {
    expect(lateCopy({ state: "other", name: "Sam", site_name: "Example Clinic" })).toEqual({
      title: "○ This one is Sam's.",
      line: "An agent asked Sam for it. Nothing for you to do.",
      button: null,
    });
  });

  it("ends a Save and try it with where the agent is", () => {
    expect(savedLine("the renewal")).toBe("✓ Signed in. Saved. The agent is back on the renewal.");
    expect(savedLine("")).toBe("✓ Signed in. Saved.");
  });
});

// ---- Requests on the Logins page ----

const REQ_NOW = new Date("2026-12-08T20:00:00Z");
const request = (over: Partial<LoginRequest> = {}): LoginRequest => ({
  id: "ask-000001",
  kind: "no_login",
  site_name: "Example Club",
  errand_title: "Renewing the membership",
  created_at: REQ_NOW.getTime() / 1000 - 12 * 60,
  for: "me",
  login_id: "",
  ...over,
});

describe("requestRowView", () => {
  it("names the request by its kind and opens the first step for each", () => {
    expect(requestRowView(request(), REQ_NOW)).toMatchObject({ title: "Example Club needs a password", href: "/logins/save/ask-000001" });
    const rejected = requestRowView(request({ kind: "rejected", login_id: "login-a", site_name: "Example Shop" }), REQ_NOW);
    expect(rejected).toMatchObject({ title: "Example Shop rejected the password", href: "/logins/login-a" });
    const locked = requestRowView(request({ kind: "locked", login_id: "login-b", site_name: "Example Power" }), REQ_NOW);
    expect(locked).toMatchObject({ title: "Example Power locked the account", href: "/logins/login-b" });
  });

  it("gives the errand and the age on the sub-line, and the Both chip for a both request", () => {
    const v = requestRowView(request({ for: "both" }), REQ_NOW);
    expect(v.sub).toBe("Renewing the membership · 12 min ago");
    expect(v.both).toBe(true);
    expect(requestRowView(request(), REQ_NOW).both).toBe(false);
  });

  it("sends a request with no login row to the Save sheet, whatever its kind", () => {
    expect(requestHref(request({ kind: "rejected", login_id: "" }))).toBe("/logins/save/ask-000001");
  });
});

describe("loginsSubline", () => {
  it("reads the requests and the saved logins, singular and plural", () => {
    expect(loginsSubline(4, 5)).toBe("4 need you · 5 saved");
    expect(loginsSubline(1, 0)).toBe("1 needs you · 0 saved");
    expect(loginsSubline(0, 5)).toBe("Nothing needs you · 5 saved");
  });

  it("keeps the hint under the requests", () => {
    expect(REQUEST_HINT).toBe("Tap to open.");
  });
});

describe("unrequestedNeeds", () => {
  it("lists a paused login with an open request once, under the request", () => {
    const shop = login({ id: "login-shop", paused: true, paused_reason: "rejected" });
    const power = login({ id: "login-power", paused: true, paused_reason: "locked" });
    expect(unrequestedNeeds([shop, power], [request({ kind: "rejected", login_id: "login-shop" })]).map((l) => l.id)).toEqual(["login-power"]);
  });

  it("keeps every paused login when the requests are unknown", () => {
    const shop = login({ id: "login-shop", paused: true, paused_reason: "rejected" });
    expect(unrequestedNeeds([shop], null)).toEqual([shop]);
  });
});

describe("retryTarget (a link to the ask, not to the login)", () => {
  const ask = (kind: string, login_id: string) => ({
    state: "pending" as const,
    ask: {
      id: "ask-0a1b2c", kind, login_id, site_key: "k", site_name: "Site", sign_in_url: "", account: "",
      errand_title: "", for: "me" as const,
    },
  });
  it("a rejected or locked ask opens its saved login, with the ask id", () => {
    for (const kind of ["rejected", "locked"]) {
      expect(retryTarget(ask(kind, "aaaaaaaaaaaaaaaaaaaaaaaa"))).toEqual({
        loginId: "aaaaaaaaaaaaaaaaaaaaaaaa", askId: "ask-0a1b2c",
      });
    }
  });
  it("no saved login, or an ask that is not pending, keeps the Save sheet or the late note", () => {
    expect(retryTarget(ask("no_login", ""))).toBeNull();
    expect(retryTarget(ask("rejected", ""))).toBeNull();
    expect(retryTarget({ state: "gone" })).toBeNull();
  });
});
