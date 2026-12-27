"use client";

import type { GraphStatus } from "@/lib/memoryBackend";
import { errorMessage } from "@/lib/memoryView";
import type { Loaded } from "./MemoryShell";

type Section = Record<string, unknown> | undefined;

function num(section: unknown, key: string): number {
  const v = (section as Section)?.[key];
  return typeof v === "number" && Number.isFinite(v) ? v : 0;
}

/** "Last night, 3:00 am", or "Last run, December 20, 3:00 am" once it is older than that. */
export function lastRunTitle(raw: string | undefined, now: Date = new Date()): string {
  const at = raw ? new Date(raw) : null;
  if (!at || Number.isNaN(at.getTime())) return "Last night";
  const time = at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).replace(/\s?([AP])M$/, (_, x) => ` ${x.toLowerCase()}m`);
  if (now.getTime() - at.getTime() < 36 * 3600 * 1000) return `Last night, ${time}`;
  return `Last run, ${at.toLocaleDateString("en-US", { month: "long", day: "numeric" })}, ${time}`;
}

/** The "Over time" sentence has to be true for this install's settings. */
export function overTime(deleteAfterDays: unknown): string {
  if (typeof deleteAfterDays === "number") {
    return (
      "Facts stay until someone removes them. Old small talk is put away, and deleted " +
      `${deleteAfterDays} ${deleteAfterDays === 1 ? "day" : "days"} later, because this install is set to do that.`
    );
  }
  return "Facts and notes stay until someone removes them. Old conversation notes move to the back, so newer things come first.";
}

export default function MemoryHowItWorks({
  status,
  assistantName,
}: {
  status: Loaded<GraphStatus>;
  assistantName: string;
}) {
  const last = status.data?.last_consolidation ?? null;
  const prune = last?.prune as Section;
  const read = last?.episodes;
  const rows: [string, number][] = last
    ? [
        ["Conversations read", num(read, "created") + num(read, "skipped_existing") + num(read, "skipped_empty") + num(read, "over_cap")],
        ["Notes written", num(read, "created")],
        ["Same facts joined", num(last.dedup, "merged")],
        ["Notes moved to the back", num(last.decay, "moved_back")],
      ]
    : [];
  if (num(prune, "returned") > 0) rows.push(["Old notes brought back", num(prune, "returned")]);
  const Name = assistantName.charAt(0).toUpperCase() + assistantName.slice(1);

  const path: [string, string][] = [
    ["While you talk", `${Name} writes down facts worth keeping and ties each one to who or what it is about.`],
    ["At every message", "It searches the whole memory and brings back what fits your words. You can test this: type a message in the search box on the map."],
    ["Every night", "It reads the day's conversations, writes short notes about them, and joins facts that say the same thing."],
    ["Over time", overTime(prune?.delete_after_days)],
    ["Private things", "Mark something private, and it comes back only in the channels that you choose."],
  ];

  return (
    <div className="how">
      <div>
        <div>
          <p className="lead">
            Every agent here shares one memory. It is a web: people, places and things, the facts about each, and how
            they connect.
          </p>
          <ol className="path">
            {path.map(([term, text]) => (
              <li key={term}>
                <b>{term}</b>
                <p>{text}</p>
              </li>
            ))}
          </ol>
        </div>

        <div className="side">
          <section aria-label="Last night">
            <h2>{lastRunTitle(last?.started ?? last?.finished)}</h2>
            {status.loading ? (
              <p role="status">Loading…</p>
            ) : status.error !== null ? (
              <div role="alert">
                <p>{errorMessage(status.error)}</p>
                <button type="button" className="mnem-retry-btn" onClick={status.reload}>
                  Try again
                </button>
              </div>
            ) : !last ? (
              <p>The first night has not come yet.</p>
            ) : (
              rows.map(([label, value]) => (
                <div key={label} className="stat">
                  <span>{label}</span>
                  <b>{value.toLocaleString("en-US")}</b>
                </div>
              ))
            )}
          </section>

          <section aria-label="To change it">
            <h2>To change it, tell {assistantName}</h2>
            <p>&ldquo;Forget the old Wi-Fi name.&rdquo;</p>
            <p>&ldquo;Keep that present private.&rdquo;</p>
            <p>&ldquo;What do you know about the car?&rdquo;</p>
          </section>
        </div>
      </div>
    </div>
  );
}
