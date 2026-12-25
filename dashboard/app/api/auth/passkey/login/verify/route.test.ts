import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

vi.mock("@simplewebauthn/server", () => ({
  verifyAuthenticationResponse: vi.fn(async () => ({
    verified: true,
    authenticationInfo: { newCounter: 1 },
  })),
  generateAuthenticationOptions: vi.fn(async () => ({ challenge: "challenge" })),
}));

let account = "alex";
vi.mock("@/lib/passkeys", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/passkeys")>();
  return {
    ...actual,
    findCredential: () => ({ id: "cred", username: account, publicKey: "AAAA", counter: 0, transports: [] }),
    takeChallenge: () => "challenge",
    updateCounter: () => {},
  };
});

async function load() {
  vi.resetModules();
  return import("./route");
}

const post = (host = "localhost:3000") =>
  new NextRequest("http://localhost/api/auth/passkey/login/verify", {
    method: "POST",
    headers: { "content-type": "application/json", host },
    body: JSON.stringify({ handle: "h", response: { id: "cred" } }),
  });

describe("POST /api/auth/passkey/login/verify", () => {
  const saved = { ...process.env };
  beforeEach(() => {
    account = "alex";
    process.env.SESSION_SECRET = "s3cret";
    process.env.DASHBOARD_USER = "alex";
    delete process.env.DASHBOARD_USERS;
    delete process.env.PASSKEY_RP_ID;
  });
  afterEach(() => {
    process.env = { ...saved };
  });

  it("mints the same session cookie the password route mints", async () => {
    const { POST } = await load();
    const res = await POST(post());
    expect(res.status).toBe(200);
    expect(res.headers.get("set-cookie")).toMatch(/^karakos_session=.*HttpOnly/i);
    expect(res.headers.get("set-cookie")).not.toMatch(/Domain=/i);
    expect(await res.json()).toEqual({ verified: true, username: "alex", home: "/" });
  });

  it("refuses the passkey of an account that is no longer configured", async () => {
    account = "sam";
    const { POST } = await load();
    const res = await POST(post());
    expect(res.status).toBe(401);
    expect(res.headers.get("set-cookie")).toBeNull();
  });

  it("is off where there is no relying party, and with no session secret", async () => {
    const { POST } = await load();
    expect((await POST(post("198.51.100.7:3000"))).status).toBe(409);
    delete process.env.SESSION_SECRET;
    expect((await POST(post())).status).toBe(500);
  });
});
