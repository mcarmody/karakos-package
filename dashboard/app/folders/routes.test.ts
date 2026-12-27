import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { NextRequest } from "next/server";
import { ALL_NAV_ITEMS, NAV_GROUPS, itemShown } from "@/app/components/navGroups";

const FILE = {
  kind: "vm",
  computer: "Studio computer",
  folders: [{ name: "Recipes", mount: "Recipes", level: "look", under: "Documents", since: "2026-12-19" }],
};
const ORIGIN = "http://localhost:3000";

let dir: string;
let api: typeof import("@/lib/api");
let upstream: ReturnType<typeof vi.fn>;

beforeEach(async () => {
  dir = mkdtempSync(join(tmpdir(), "folders-route-"));
  mkdirSync(join(dir, "data"));
  vi.stubEnv("KARAKOS_HOME", dir);
  vi.stubEnv("SESSION_SECRET", "test-secret-for-vitest");
  vi.stubEnv("DASHBOARD_PERMISSIONS", JSON.stringify({
    kid: { pages: ["/chat", "/folders", "/api/folders"] },
    helper: { pages: ["/settings", "/folders", "/api/folders"] },
  }));
  upstream = vi.fn(async () => new Response(JSON.stringify({ folders: [{ name: "Recipes" }] }), { status: 200 }));
  vi.stubGlobal("fetch", upstream);
  vi.resetModules();
  api = await import("@/lib/api");
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  rmSync(dir, { recursive: true, force: true });
});

const writeFile = (content: unknown) =>
  writeFileSync(join(dir, "data", "shared-folders.json"), typeof content === "string" ? content : JSON.stringify(content));

function req(method: string, path: string, user: string | null, body?: unknown, origin: string | null = ORIGIN) {
  const headers = new Headers({ host: "localhost:3000" });
  if (user) headers.set("cookie", `karakos_session=${api.generateSessionToken(user)}`);
  if (origin) headers.set("origin", origin);
  return new NextRequest(`${ORIGIN}${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
}

const routes = async () => ({
  list: (await import("@/app/api/folders/route")).GET,
  stop: (await import("@/app/api/folders/stop/route")).POST,
  refuse: (await import("@/app/api/folders/refuse/route")).POST,
});

describe("the routes of Shared folders", () => {
  it("an account that may not open Settings gets 403, no folder name and nothing is sent on", async () => {
    const { list, stop, refuse } = await routes();
    const answers = [
      await list(req("GET", "/api/folders", "kid")),
      await stop(req("POST", "/api/folders/stop", "kid", { mount: "Recipes" })),
      await refuse(req("POST", "/api/folders/refuse", "kid", { id: "0123456789" })),
    ];
    for (const res of answers) {
      expect(res.status).toBe(403);
      expect(await res.text()).toBe('{"error":"Forbidden"}');
    }
    expect(upstream).not.toHaveBeenCalled();
  });

  it("401 without a session", async () => {
    const { list, stop, refuse } = await routes();
    for (const res of [await list(req("GET", "/api/folders", null)), await stop(req("POST", "/x", null, {})), await refuse(req("POST", "/x", null, {}))]) {
      expect(res.status).toBe(401);
    }
    expect(upstream).not.toHaveBeenCalled();
  });

  it("an account that may open Settings reads the list", async () => {
    const { list } = await routes();
    for (const user of ["owner", "helper"]) {
      const res = await list(req("GET", "/api/folders", user));
      expect(res.status).toBe(200);
      expect(await res.text()).toContain("Recipes");
    }
  });

  it("changing routes refuse a request from another site", async () => {
    const { stop, refuse } = await routes();
    for (const origin of ["https://elsewhere.example", null]) {
      expect((await stop(req("POST", "/api/folders/stop", "owner", { mount: "Recipes" }, origin))).status).toBe(403);
      expect((await refuse(req("POST", "/api/folders/refuse", "owner", { id: "0123456789" }, origin))).status).toBe(403);
    }
    expect(upstream).not.toHaveBeenCalled();
  });

  it("stop and refuse send one call each; refuse can only refuse", async () => {
    const { stop, refuse } = await routes();
    expect((await stop(req("POST", "/api/folders/stop", "owner", { mount: "Recipes" }))).status).toBe(200);
    expect((await refuse(req("POST", "/api/folders/refuse", "owner", { id: "0123456789", state: "allowed" }))).status).toBe(200);
    expect(upstream.mock.calls.map(([url, init]) => [String(url).replace(/^https?:\/\/[^/]+/, ""), init.body])).toEqual([
      ["/folders/stops", '{"mount":"Recipes"}'],
      ["/folders/requests/0123456789/settle", '{"state":"refused"}'],
    ]);
  });

  it("an id that is not one is not put into an address", async () => {
    const { refuse } = await routes();
    expect((await refuse(req("POST", "/api/folders/refuse", "owner", { id: "../agents" }))).status).toBe(400);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("passes on a finished request and hides other failures", async () => {
    const { refuse } = await routes();
    upstream.mockResolvedValueOnce(new Response("{}", { status: 409 }));
    expect((await refuse(req("POST", "/api/folders/refuse", "owner", { id: "0123456789" }))).status).toBe(409);
    upstream.mockRejectedValueOnce(new Error("down"));
    expect((await refuse(req("POST", "/api/folders/refuse", "owner", { id: "0123456789" }))).status).toBe(502);
  });

  it("the middleware stops the page and the API for such an account", async () => {
    const { middleware } = await import("@/middleware");
    expect(middleware(req("GET", "/api/folders", "kid")).status).toBe(403);
    expect(middleware(req("GET", "/folders", "kid")).headers.get("location")).toContain("/");
    expect(middleware(req("GET", "/folders", "kid")).status).toBe(307);
    expect(middleware(req("GET", "/api/folders", "helper")).status).toBe(200);
    expect(middleware(req("GET", "/folders", "owner")).status).toBe(200);
  });
});

describe("the menu entry", () => {
  const whoami = async (user: string) => {
    const { GET } = await import("@/app/api/whoami/route");
    return (await (await GET(req("GET", "/api/whoami", user))).json()).sharedFolders;
  };

  it("is under System, before Logins", () => {
    const system = NAV_GROUPS.find((g) => g.title === "system")!.items.map((i) => i.label);
    expect(system.indexOf("Shared folders")).toBe(system.indexOf("Logins") - 1);
    const item = ALL_NAV_ITEMS.find((i) => i.href === "/folders")!;
    expect(itemShown(item, { sharedFolders: false })).toBe(false);
    expect(itemShown(item, { sharedFolders: true })).toBe(true);
  });

  it("shows only when the file is there and whole", async () => {
    expect(await whoami("owner")).toBe(false);
    writeFile("{");
    expect(await whoami("owner")).toBe(false);
    writeFile({ ...FILE, kind: "local" });
    expect(await whoami("owner")).toBe(false);
    writeFile({ ...FILE, folders: [{ ...FILE.folders[0], mount: "../x" }] });
    expect(await whoami("owner")).toBe(false);
    writeFile(FILE);
    expect(await whoami("owner")).toBe(true);
    expect(await whoami("kid")).toBe(false);
  });
});
