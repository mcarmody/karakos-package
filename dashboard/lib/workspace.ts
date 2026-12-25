import { homedir } from "os";
import { join } from "path";

// Same order as lib/paths.py, with the fallback lib/db.ts uses. Read per call so tests can redirect it.
export const workspaceRoot = (): string =>
  process.env.KARAKOS_HOME || process.env.WORKSPACE_ROOT || join(homedir(), ".karakos/workspace");
