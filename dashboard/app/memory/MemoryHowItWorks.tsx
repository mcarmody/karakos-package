"use client";

import type { GraphStatus } from "@/lib/memoryBackend";
import { formatWhen } from "@/lib/memoryView";

function num(obj: Record<string, unknown> | undefined, key: string): number {
  const v = obj?.[key];
  return typeof v === "number" && Number.isFinite(v) ? v : 0;
}

export default function MemoryHowItWorks({ status }: { status: GraphStatus | null }) {
  const last = status?.last_consolidation ?? null;
  const done = last ? formatWhen(last.finished ?? last.started) : "";
  const episodes = last?.episodes as Record<string, unknown> | undefined;
  const dedup = last?.dedup as Record<string, unknown> | undefined;
  const decay = last?.decay as Record<string, unknown> | undefined;
  const prune = last?.prune as Record<string, unknown> | undefined;

  const conversationsRead =
    num(episodes, "created") +
    num(episodes, "skipped_existing") +
    num(episodes, "skipped_empty") +
    num(episodes, "over_cap");
  const notesWritten = num(episodes, "created");
  const sameFactsJoined = num(dedup, "merged");
  const notesMoved = num(decay, "decayed");
  const notesRestored = num(prune, "restored");

  return (
    <div className="how">
      <div>
        <div>
          <p className="lead">
            Every agent here shares one memory. It is a web: people, places and things, the facts about each, and how
            they connect.
          </p>
          <ol className="path">
            <li>
              <b>While you talk</b>
              <p>Your assistant writes down facts worth keeping and ties each one to who or what it is about.</p>
            </li>
            <li>
              <b>At every message</b>
              <p>
                It searches the whole memory and brings back what fits your words. You can test this: type a message in
                the search box on the map.
              </p>
            </li>
            <li>
              <b>Every night</b>
              <p>
                It reads the day&apos;s conversations, writes a short note about each, joins facts that say the same
                thing, and renews the connections.
              </p>
            </li>
            <li>
              <b>Over time</b>
              <p>
                Facts and notes stay until someone removes them. Age changes only the order, so older notes move
                behind newer ones.
              </p>
            </li>
            <li>
              <b>Private things</b>
              <p>Mark something private, and it comes back only in the channels that you choose.</p>
            </li>
          </ol>
        </div>

        <div className="side">
          <section aria-label="Last night summary">
            <h2>{last ? (done ? `Last night, ${done}` : "Last night") : "Last night"}</h2>
            {!last ? (
              <p>The first night has not come yet.</p>
            ) : (
              <>
                <div className="stat">
                  <span>Conversations read</span>
                  <b>{conversationsRead}</b>
                </div>
                <div className="stat">
                  <span>Notes written</span>
                  <b>{notesWritten}</b>
                </div>
                <div className="stat">
                  <span>Same facts joined</span>
                  <b>{sameFactsJoined}</b>
                </div>
                <div className="stat">
                  <span>Notes moved back</span>
                  <b>{notesMoved}</b>
                </div>
                {notesRestored > 0 && (
                  <div className="stat">
                    <span>Old notes brought back</span>
                    <b>{notesRestored}</b>
                  </div>
                )}
              </>
            )}
          </section>

          <section aria-label="Commands">
            <h2>To change it, tell your assistant</h2>
            <p>&ldquo;Forget the old Wi-Fi name.&rdquo;</p>
            <p>&ldquo;Keep this present private.&rdquo;</p>
            <p>&ldquo;What do you know about the car?&rdquo;</p>
          </section>
        </div>
      </div>
    </div>
  );
}
