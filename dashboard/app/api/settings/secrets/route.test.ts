import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mkdtempSync, readFileSync, rmSync, statSync, mkdirSync, readdirSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";

let root: string;
let POST: typeof import("./route").POST;
let GET: typeof import("./route").GET;
let cookie: string;
const VALUE = "MARKER-VALUE-must-never-appear-12345";

beforeEach(async () => {
  root = mkdtempSync(join(tmpdir(), "dropbox-test-"));
  process.env.SECRETS_DIR = join(root, "secrets");
  process.env.DROPBOX_DIR = join(root, "dropbox");
  process.env.SESSION_SECRET = "test-secret-for-vitest";
  vi.resetModules();
  const api = await import("@/lib/api");
  cookie = api.generateSessionToken("owner");
  ({ POST, GET } = await import("./route"));
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  delete process.env.SECRETS_DIR;
  delete process.env.DROPBOX_DIR;
  rmSync(root, { recursive: true, force: true });
});

function req(method: string, body?: unknown, o: { cookie?: string | null; origin?: string | null } = {}) {
  const h = new Headers({ "content-type": "application/json", host: "dash.test" });
  const c = o.cookie === undefined ? cookie : o.cookie;
  if (c) h.set("cookie", `karakos_session=${c}`);
  const origin = o.origin === undefined ? "http://dash.test" : o.origin;
  if (origin) h.set("origin", origin);
  return new NextRequest("http://dash.test/api/settings/secrets", {
    method,
    headers: h,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

describe("credential drop box", () => {
  it("writes the file 0600, audits without the value, never echoes it", async () => {
    const res = await POST(req("POST", { name: "ai-gateway-token", value: VALUE, note: "gw" }));
    expect(res.status).toBe(200);
    const text = await res.text();
    expect(text).not.toContain(VALUE);
    const f = join(root, "secrets/ai-gateway-token");
    expect(readFileSync(f, "utf8")).toBe(VALUE);
    expect(statSync(f).mode & 0o777).toBe(0o600);
    const audit = readFileSync(join(root, "dropbox/audit.log"), "utf8");
    expect(audit).not.toContain(VALUE);
    expect(JSON.parse(audit.trim())).toMatchObject({ name: "ai-gateway-token", user: "owner", action: "create" });
    expect(readFileSync(join(root, "dropbox/index.json"), "utf8")).not.toContain(VALUE);
    expect(readdirSync(join(root, "secrets")).filter((n) => n.endsWith(".tmp"))).toEqual([]);
    const list = await (await GET(req("GET"))).text();
    expect(list).not.toContain(VALUE);
    expect(list).toContain("ai-gateway-token");
  });

  it("requires explicit confirm to overwrite, and errors never carry the value", async () => {
    await POST(req("POST", { name: "abc", value: "one-one" }));
    const r = await POST(req("POST", { name: "abc", value: VALUE }));
    expect(r.status).toBe(409);
    expect(await r.text()).not.toContain(VALUE);
    expect(readFileSync(join(root, "secrets/abc"), "utf8")).toBe("one-one");
    const ok = await POST(req("POST", { name: "abc", value: VALUE, confirmOverwrite: true }));
    expect(ok.status).toBe(200);
    expect((await ok.json()).action).toBe("overwrite");
    expect(readFileSync(join(root, "dropbox/audit.log"), "utf8")).not.toContain(VALUE);
  });

  it("rejects bad names (traversal, uppercase, short)", async () => {
    for (const name of ["../x", "Abc", "a", ".hidden", "a/b", "x".repeat(65)]) {
      const r = await POST(req("POST", { name, value: VALUE }));
      expect(r.status).toBe(400);
      expect(await r.text()).not.toContain(VALUE);
    }
  });

  it("rejects no session and cross-origin writes", async () => {
    expect((await POST(req("POST", { name: "abc", value: VALUE }, { cookie: null }))).status).toBe(401);
    expect((await POST(req("POST", { name: "abc", value: VALUE }, { origin: "http://evil.test" }))).status).toBe(403);
    expect((await POST(req("POST", { name: "abc", value: VALUE }, { origin: null }))).status).toBe(403);
  });

  it("refuses an account without unrestricted pages, for reads and writes", async () => {
    vi.stubEnv("DASHBOARD_PERMISSIONS", JSON.stringify({ guest: { pages: ["/settings"] } }));
    const api = await import("@/lib/api");
    const guest = api.generateSessionToken("guest");
    expect((await GET(req("GET", undefined, { cookie: guest }))).status).toBe(403);
    const r = await POST(req("POST", { name: "abc", value: VALUE }, { cookie: guest }));
    expect(r.status).toBe(403);
    expect(await r.text()).not.toContain(VALUE);
  });

  it("keeps the value out of the console and out of a failed write's reply", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((m) =>
      vi.spyOn(console, m).mockImplementation(() => {}),
    );
    // The secrets folder cannot be created: its path is a file.
    mkdirSync(join(root, "dropbox"), { recursive: true });
    await POST(req("POST", { name: "abc", value: "seed-seed" }));
    process.env.SECRETS_DIR = join(root, "secrets", "abc");
    const r = await POST(req("POST", { name: "xyz", value: VALUE }));
    expect(r.status).toBe(500);
    expect(await r.json()).toEqual({ error: "Write failed" });
    const audit = readFileSync(join(root, "dropbox/audit.log"), "utf8");
    expect(audit).not.toContain(VALUE);
    expect(audit).toContain('"ok":false');
    expect(JSON.stringify(spies.flatMap((s) => s.mock.calls))).not.toContain(VALUE);
    expect(process.argv.join(" ")).not.toContain(VALUE);
  });

  it("refuses the login store's key and token as names, and does not list them", async () => {
    mkdirSync(join(root, "secrets"), { recursive: true });
    for (const name of ["logins-key", "logins-release-token"]) {
      writeFileSync(join(root, "secrets", name), "original");
      const res = await POST(req("POST", { name, value: VALUE, confirmOverwrite: true }));
      expect(res.status).toBe(400);
      expect(await res.text()).not.toContain(VALUE);
      expect(readFileSync(join(root, "secrets", name), "utf8")).toBe("original");
    }
    const list = await (await GET(req("GET"))).text();
    expect(list).not.toContain("logins-");
  });

  it("defaults to owner-only folders inside the workspace", async () => {
    delete process.env.SECRETS_DIR;
    delete process.env.DROPBOX_DIR;
    vi.stubEnv("KARAKOS_HOME", "");
    vi.stubEnv("WORKSPACE_ROOT", root);
    // A folder someone made by hand is tightened on the next save.
    mkdirSync(join(root, "config", "secrets"), { recursive: true, mode: 0o755 });
    const res = await POST(req("POST", { name: "abc", value: VALUE }));
    expect(res.status).toBe(200);
    expect(readFileSync(join(root, "config/secrets/abc"), "utf8")).toBe(VALUE);
    expect(statSync(join(root, "config/secrets")).mode & 0o777).toBe(0o700);
    expect(statSync(join(root, "data/dropbox")).mode & 0o777).toBe(0o700);
    expect(readdirSync(join(root, "data/dropbox")).sort()).toEqual(["audit.log", "index.json"]);
  });
});
