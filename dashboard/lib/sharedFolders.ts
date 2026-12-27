/**
 * Whether this installation shares folders of a computer: the app outside the virtual machine writes
 * data/shared-folders.json, and the dashboard only reads it. Server side.
 */
import { readFileSync, statSync } from "fs";
import { join } from "path";
import { workspaceRoot } from "@/lib/workspace";

const MAX_BYTES = 256 * 1024;
const MOUNT_RE = /^[A-Za-z0-9_-][A-Za-z0-9._-]{0,254}$/;

/** The same rules as read_shared in lib/folder_requests.py: missing or damaged means no shared folders. */
export function hasSharedFolders(): boolean {
  try {
    const path = join(workspaceRoot(), "data", "shared-folders.json");
    if (statSync(path).size > MAX_BYTES) return false;
    const data = JSON.parse(readFileSync(path, "utf-8"));
    return (
      data.kind === "vm" &&
      typeof data.computer === "string" &&
      Array.isArray(data.folders) &&
      data.folders.every(
        (f: Record<string, unknown>) =>
          ["name", "mount", "level", "under", "since"].every((k) => typeof f[k] === "string") &&
          (f.level === "look" || f.level === "change") &&
          MOUNT_RE.test(f.mount as string),
      )
    );
  } catch {
    return false;
  }
}
