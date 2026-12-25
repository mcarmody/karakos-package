/**
 * The package's asks (docs/ASKS.md), as the dashboard reads them: one JSON file
 * per ask under the ask state dir (config/asks.json `state_dir`, default
 * data/asks). Closing one goes through bin/ask.py, which owns the files, their
 * locks and the Discord message.
 */

import { execFile } from "child_process";
import { readFile, readdir } from "fs/promises";
import { isAbsolute, join, relative, resolve } from "path";
import { workspaceRoot } from "@/lib/workspace";

export const ASK_ID_RE = /^ask-[0-9a-f]{6,32}$/;
const RESOLVE_MS = 30_000;

export interface PendingAsk {
  id: string;
  created_at: number;
  /** Set on a login ask by bin/login-ask.py. */
  login?: Record<string, unknown>;
}

async function askDir(): Promise<string | null> {
  const root = workspaceRoot();
  let rel = "data/asks";
  try {
    const cfg: unknown = JSON.parse(await readFile(join(root, "config", "asks.json"), "utf8"));
    const set = cfg && typeof cfg === "object" ? (cfg as Record<string, unknown>).state_dir : undefined;
    if (set !== undefined) rel = typeof set === "string" ? set : "";
  } catch {
    /* no config: the default */
  }
  // As lib/ask_config.py: a relative path that stays under the workspace.
  if (!rel || isAbsolute(rel)) return null;
  const inside = relative(resolve(root), resolve(root, rel));
  return inside.startsWith("..") ? null : join(root, rel);
}

export async function fetchPendingAsks(): Promise<{ asks: PendingAsk[] }> {
  const dir = await askDir();
  if (!dir) return { asks: [] };
  let names: string[];
  try {
    names = await readdir(dir);
  } catch {
    return { asks: [] };
  }
  const asks: PendingAsk[] = [];
  for (const name of names.sort()) {
    if (!name.endsWith(".json") || !ASK_ID_RE.test(name.slice(0, -5))) continue;
    try {
      const a = JSON.parse(await readFile(join(dir, name), "utf8")) as Record<string, unknown>;
      if (a.id !== name.slice(0, -5) || (a.status !== "pending" && a.status !== "open")) continue;
      asks.push({
        id: a.id as string,
        created_at: Number(a.created_at ?? a.created) || 0,
        ...(a.login && typeof a.login === "object" ? { login: a.login as Record<string, unknown> } : {}),
      });
    } catch {
      /* half-written or not ours */
    }
  }
  return { asks };
}

/** `bin/ask.py resolve`. True when it closed the ask. */
export function resolveAsk(id: string, note: string): Promise<boolean> {
  if (!ASK_ID_RE.test(id)) return Promise.resolve(false);
  const root = workspaceRoot();
  return new Promise((done) => {
    execFile(
      "python3",
      [join(root, "bin", "ask.py"), "resolve", id, `--note=${note}`],
      { cwd: root, env: { ...process.env, KARAKOS_HOME: root }, timeout: RESOLVE_MS },
      (err) => done(!err)
    );
  });
}
