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

it.each(["timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP", "created_at TEXT DEFAULT (datetime('now'))"])("reports spend and the limits the agent server enforces (%s)", async (time) => {
  const path = join(dir, "agent-server.db");
  const db = new Database(path);
  db.exec(`CREATE TABLE cost_events (agent TEXT, cost_delta REAL, input_tokens INTEGER, output_tokens INTEGER, session_id TEXT, ${time})`);
  db.prepare("INSERT INTO cost_events (agent, cost_delta, input_tokens, output_tokens, session_id) VALUES (?, ?, 10, 5, 's1')").run("hearth", 1.5);
  db.close();
  vi.stubEnv("AGENT_SERVER_DB_PATH", path);
  vi.stubEnv("COST_DAILY_LIMIT", "5");
  vi.stubEnv("COST_MONTHLY_LIMIT", "10");
  const { GET } = await import("./route");
  const body = await (await GET(new NextRequest("http://localhost/api/cost"))).json();
  expect(body.daily).toEqual({ hearth: 1.5 });
  expect(body.limits).toEqual({ daily_limit: 5, monthly_limit: 10 });
  const metrics = await import("../conversations/metrics/route");
  const { conversations } = await (await metrics.GET(new NextRequest("http://localhost/api/conversations/metrics"))).json();
  expect(conversations).toMatchObject([{ agent: "hearth", session_id: "s1", turns: 1, total_tokens: 15, cost: 1.5 }]);
});
