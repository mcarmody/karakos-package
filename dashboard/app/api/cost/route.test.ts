import { mkdtempSync, rmSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import Database from "better-sqlite3";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => ({ isAuthenticated: () => true, unauthorizedResponse: () => new Response(null, { status: 401 }) }));

let dir: string;
beforeEach(() => {
  vi.resetModules();
  dir = mkdtempSync(join(tmpdir(), "cost-"));
});
afterEach(() => {
  vi.unstubAllEnvs();
  rmSync(dir, { recursive: true, force: true });
});

it("reports spend and the limits the agent server enforces", async () => {
  const path = join(dir, "agent-server.db");
  const db = new Database(path);
  db.exec("CREATE TABLE cost_events (agent TEXT, cost_delta REAL, created_at TEXT DEFAULT (datetime('now')))");
  db.prepare("INSERT INTO cost_events (agent, cost_delta) VALUES (?, ?)").run("hearth", 1.5);
  db.close();
  vi.stubEnv("AGENT_SERVER_DB_PATH", path);
  vi.stubEnv("COST_DAILY_LIMIT", "5");
  vi.stubEnv("COST_MONTHLY_LIMIT", "10");
  const { GET } = await import("./route");
  const body = await (await GET(new NextRequest("http://localhost/api/cost"))).json();
  expect(body.daily).toEqual({ hearth: 1.5 });
  expect(body.limits).toEqual({ daily_limit: 5, monthly_limit: 10 });
});
