/**
 * Read-only views of the login event log. Nothing
 * here returns an errand_id or a ciphertext column. Nothing here logs.
 */

import type Database from "better-sqlite3";
import type { EventKind } from "@/lib/logins/store";

export interface EventView {
  id: string;
  login_id: string;
  kind: EventKind;
  who: string;
  errand_title: string | null;
  state: string | null;
  step: string | null;
  ts: number;
}

interface EventRow {
  id: string;
  login_id: string;
  kind: EventKind;
  principal_or_agent: string;
  errand_title: string | null;
  state: string | null;
  step: string | null;
  ts: number;
}

const toView = (r: EventRow): EventView => ({
  id: r.id,
  login_id: r.login_id,
  kind: r.kind,
  who: r.principal_or_agent,
  errand_title: r.errand_title,
  state: r.state,
  step: r.step,
  ts: r.ts,
});

const COLUMNS = "id, login_id, kind, principal_or_agent, errand_title, state, step, ts";
const COLUMNS_JOINED = COLUMNS.split(", ").map((c) => `e.${c}`).join(", ");

/** Events of one login, newest first. */
export function eventsFor(db: Database.Database, loginId: string, limit = 50): EventView[] {
  const rows = db
    .prepare(
      `SELECT ${COLUMNS} FROM login_events
       WHERE login_id = ? ORDER BY rowid DESC LIMIT ?`
    )
    .all(loginId, limit) as EventRow[];
  return rows.map(toView);
}

/**
 * Events on logins `principal` may see (their own, or shared), at or after
 * `sinceSec`, newest first. A deleted login's events drop out with the join.
 */
export function activityFor(
  db: Database.Database,
  principal: string,
  sinceSec: number,
  limit = 200
): EventView[] {
  const rows = db
    .prepare(
      `SELECT ${COLUMNS_JOINED} FROM login_events e
       JOIN logins l ON l.id = e.login_id
       WHERE (l.owner = ? OR l.owner = 'shared') AND e.ts >= ?
       ORDER BY e.rowid DESC LIMIT ?`
    )
    .all(principal, sinceSec, limit) as EventRow[];
  return rows.map(toView);
}
