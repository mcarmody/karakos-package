/** What GET /api/folders answers (the agent server's GET /folders). Safe to import from the browser. */
export type FolderLevel = "look" | "change";

export interface SharedFolder {
  name: string;
  mount: string;
  level: FolderLevel;
  under: string;
  /** YYYY-MM-DD, as the computer wrote it. */
  since: string;
  /** "Stop sharing" was pressed and the folder is still there. */
  stopping: boolean;
}

export interface FolderRequest {
  id: string;
  agent: string;
  folder: string | null;
  level: FolderLevel;
  reason: string;
}

export interface FoldersView {
  available: boolean;
  computer: string | null;
  folders: SharedFolder[];
  requests: FolderRequest[];
}
