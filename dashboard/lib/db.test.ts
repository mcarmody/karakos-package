import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

describe("AGENT_SERVER_DB", () => {
  beforeEach(() => vi.resetModules());
  afterEach(() => vi.unstubAllEnvs());

  it("defaults to the file bin/agent-server.py creates under the workspace root", async () => {
    vi.stubEnv("WORKSPACE_ROOT", "/srv/karakos");
    vi.stubEnv("AGENT_SERVER_DB_PATH", "");
    const { AGENT_SERVER_DB } = await import("./db");
    expect(AGENT_SERVER_DB).toBe("/srv/karakos/data/memory/agent-server.db");
  });

  it("lets AGENT_SERVER_DB_PATH win", async () => {
    vi.stubEnv("WORKSPACE_ROOT", "/srv/karakos");
    vi.stubEnv("AGENT_SERVER_DB_PATH", "/elsewhere/a.db");
    const { AGENT_SERVER_DB } = await import("./db");
    expect(AGENT_SERVER_DB).toBe("/elsewhere/a.db");
  });
});
