import { beforeEach, describe, expect, it, vi } from "vitest";
import type { PendingAsk } from "@/lib/asks";

// What a principal sees of a login ask, and closing one when a save settles it.
vi.mock("@/lib/asks", async () => {
  const actual = await vi.importActual<typeof import("@/lib/asks")>("@/lib/asks");
  return { ...actual, fetchPendingAsks: vi.fn(), resolveAsk: vi.fn() };
});
const ask = (id: string, login: PendingAsk["login"] | undefined, over: Partial<PendingAsk> = {}): PendingAsk => ({
  id,
  created_at: 1,
  ...(login ? { login } : {}),
  ...over,
});

const login = (over: Record<string, string> = {}) => ({
  state: "no_login",
  site_key: "club-swim-example",
  site_name: "Example Club",
  sign_in_url: "https://club.example.invalid/login",
  account: "logins-fixture-7f3a@example.invalid",
  for_principal: "alex",
  errand_id: "e1",
  errand_title: "Membership renewal",
  login_id: "",
  ...over,
});

let lib: typeof import("./asks");
let asksLib: typeof import("@/lib/asks");

beforeEach(async () => {
  vi.clearAllMocks();
  process.env.DASHBOARD_USER = "alex";
  process.env.DASHBOARD_USERS = "sam:x";
  lib = await import("./asks");
  asksLib = await import("@/lib/asks");
});

describe("viewFor", () => {
  const asks = [
    ask("ask-000001", login()),
    ask("ask-000002", login({ for_principal: "sam", site_name: "Example Clinic" })),
    ask("ask-000003", login({ for_principal: "both" })),
    ask("ask-000004", undefined),
  ];

  it("opens a pending ask for the caller with the owner defaulted from for_principal", () => {
    const v = lib.viewFor(asks, "ask-000001", "alex");
    expect(v).toMatchObject({ state: "pending", ask: { site_name: "Example Club", errand_title: "Membership renewal", for: "me", account: "logins-fixture-7f3a@example.invalid" } });
  });

  it("maps both to the shared owner for either principal", () => {
    for (const who of ["alex", "sam"] as const) {
      expect(lib.viewFor(asks, "ask-000003", who)).toMatchObject({ state: "pending", ask: { for: "both" } });
    }
  });

  it("names only the site and the person for the other principal's private login", () => {
    const v = lib.viewFor(asks, "ask-000002", "alex");
    expect(v).toEqual({ state: "other", name: "Sam", site_name: "Example Clinic" });
  });

  it("reads an unknown id, a non-login ask or an empty list as gone", () => {
    expect(lib.viewFor(asks, "ask-0000ff", "alex")).toEqual({ state: "gone" });
    expect(lib.viewFor(asks, "ask-000004", "alex")).toEqual({ state: "gone" });
    expect(lib.viewFor([], "ask-000001", "alex")).toEqual({ state: "gone" });
  });
});

describe("countNeeding", () => {
  it("counts login asks for the caller or for both, and nothing else", () => {
    const asks = [
      ask("ask-000001", login()),
      ask("ask-000002", login({ for_principal: "sam" })),
      ask("ask-000003", login({ for_principal: "both" })),
      ask("ask-000004", undefined),
    ];
    expect(lib.countNeeding(asks, "alex")).toBe(2);
    expect(lib.countNeeding(asks, "sam")).toBe(2);
    expect(lib.countNeeding([], "alex")).toBe(0);
  });
});

describe("resolveForSave", () => {
  const args = { principal: "alex" as const, askId: "ask-000001", siteKey: "club-swim-example" };

  function pending(...asks: ReturnType<typeof ask>[]) {
    vi.mocked(asksLib.fetchPendingAsks).mockResolvedValue({ asks });
  }

  it("closes the ask once with '<Principal> saved the <Site> login'", async () => {
    pending(ask("ask-000001", login()));
    vi.mocked(asksLib.resolveAsk).mockResolvedValue(true);
    await expect(lib.resolveForSave(args)).resolves.toBe("resolved");
    expect(asksLib.resolveAsk).toHaveBeenCalledTimes(1);
    const [id, note] = vi.mocked(asksLib.resolveAsk).mock.calls[0];
    expect(id).toBe("ask-000001");
    expect(note).toBe("Alex saved the Example Club login");
  });

  it("closes a retried ask with '<Principal> asked to try the <Site> login again'", async () => {
    pending(ask("ask-000001", login()));
    vi.mocked(asksLib.resolveAsk).mockResolvedValue(true);
    await expect(lib.resolveForSave({ ...args, action: "retry" })).resolves.toBe("resolved");
    expect(vi.mocked(asksLib.resolveAsk).mock.calls[0][1]).toBe("Alex asked to try the Example Club login again");
  });

  it("closes a both ask for Sam, in her name", async () => {
    pending(ask("ask-000001", login({ for_principal: "both" })));
    vi.mocked(asksLib.resolveAsk).mockResolvedValue(true);
    await lib.resolveForSave({ ...args, principal: "sam" });
    expect(vi.mocked(asksLib.resolveAsk).mock.calls[0][1]).toBe("Sam saved the Example Club login");
  });

  it("never throws or fails the caller when the ask cannot be closed", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    pending(ask("ask-000001", login()));
    vi.mocked(asksLib.resolveAsk).mockResolvedValueOnce(false);
    await expect(lib.resolveForSave(args)).resolves.toBe("failed");
    vi.mocked(asksLib.resolveAsk).mockRejectedValueOnce(new Error("down"));
    await expect(lib.resolveForSave(args)).resolves.toBe("failed");
    // A fixed line only: no sign-in page, no account, no token.
    for (const call of spy.mock.calls) expect(String(call[0])).not.toMatch(/example\.invalid|fixture|Bearer/);
    spy.mockRestore();
  });

  it("closes nothing when the ask is gone, someone else's, or for another site", async () => {
    pending();
    await expect(lib.resolveForSave(args)).resolves.toBe("skipped");
    pending(ask("ask-000001", login({ for_principal: "sam" })));
    await expect(lib.resolveForSave(args)).resolves.toBe("skipped");
    pending(ask("ask-000001", login()));
    await expect(lib.resolveForSave({ ...args, siteKey: "shop-example" })).resolves.toBe("skipped");
    await expect(lib.resolveForSave({ ...args, askId: "not-an-ask" })).resolves.toBe("skipped");
    expect(asksLib.resolveAsk).not.toHaveBeenCalled();
  });
});

describe("requestsFor", () => {
  it("drops an ask for the other person and keeps a both ask", () => {
    const asks = [
      ask("ask-000001", login({ login_id: "" }), { created_at: 1 }),
      ask("ask-000002", login({ for_principal: "sam" }), { created_at: 1 }),
      ask("ask-000003", login({ for_principal: "both", state: "rejected", login_id: "login-b" }), { created_at: 2 }),
      ask("ask-000004", undefined),
    ];
    const mine = lib.requestsFor(asks, "alex");
    expect(mine.map((r) => r.id)).toEqual(["ask-000003", "ask-000001"]);
    expect(mine.find((r) => r.id === "ask-000003")).toMatchObject({ for: "both", kind: "rejected", login_id: "login-b" });
    expect(lib.requestsFor(asks, "sam").map((r) => r.id)).toEqual(["ask-000003", "ask-000002"]);
  });

  it("never carries the sign-in page, the account or the site message", () => {
    const asks = [ask("ask-000001", login({ state: "locked", login_id: "login-a" }), { created_at: 1 })];
    const text = JSON.stringify(lib.requestsFor(asks, "alex"));
    expect(text).not.toContain("club.example.invalid");
    expect(text).not.toContain("logins-fixture-7f3a");
    expect(text).not.toContain("sign_in_url");
    expect(text).not.toContain("account");
    expect(text).not.toContain("site_message");
    expect(Object.keys(lib.requestsFor(asks, "alex")[0]).sort()).toEqual(
      ["created_at", "errand_title", "for", "id", "kind", "login_id", "site_name"].sort()
    );
  });

  it("lists newest first and reads a seconds or millisecond created_at the same way", () => {
    const asks = [
      ask("ask-000001", login(), { created_at: 1_700_000_000 }),
      ask("ask-000002", login(), { created_at: 1_800_000_000_000 }),
      ask("ask-000003", login(), { created_at: 1_750_000_000 }),
    ];
    expect(lib.requestsFor(asks, "alex").map((r) => r.id)).toEqual(["ask-000002", "ask-000003", "ask-000001"]);
  });

  it("is empty for a principal with no request, and its length is countNeeding", () => {
    const asks = [ask("ask-000001", login({ for_principal: "sam" })), ask("ask-000002", undefined)];
    expect(lib.requestsFor(asks, "alex")).toEqual([]);
    expect(lib.countNeeding(asks, "alex")).toBe(lib.requestsFor(asks, "alex").length);
  });
});
