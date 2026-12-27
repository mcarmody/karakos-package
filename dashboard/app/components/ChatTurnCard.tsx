"use client";

import React from "react";
import { formatCardDuration, type TurnCardItem, type TurnCardState } from "@/lib/chatMirror";

const WINDOW_THRESHOLD = 10;
const WINDOW_BEFORE = 2;
const WINDOW_AFTER = 3;

function windowRange(items: TurnCardItem[]): [number, number] {
  const n = items.length;
  if (n <= WINDOW_THRESHOLD) return [0, n];
  let cur = items.findIndex((it) => it.status === "active");
  if (cur < 0) cur = items.findIndex((it) => it.status === "failed");
  if (cur < 0) cur = items.findIndex((it) => it.status === "pending");
  if (cur < 0) cur = n - 1;
  return [Math.max(0, cur - WINDOW_BEFORE), Math.min(n, cur + 1 + WINDOW_AFTER)];
}

function effectiveStatus(card: TurnCardState): TurnCardState["status"] {
  if (card.status === "done" && card.items.length > 0) {
    if (card.items.some((it) => it.status !== "done")) return "partial";
  }
  return card.status;
}

function StepIcon({ status }: { status: TurnCardItem["status"] }) {
  if (status === "active") {
    return (
      <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M8 6l9 6-9 6z" fill="currentColor" stroke="currentColor" strokeWidth="2" />
      </svg>
    );
  }
  if (status === "done") {
    return (
      <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M5 5h14v14H5zM8.5 12.2l2.6 2.6 4.6-5.2" />
      </svg>
    );
  }
  if (status === "failed") {
    return (
      <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M6 6l12 12M18 6l-12 12" />
      </svg>
    );
  }
  return (
    <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M5 5h14v14H5z" />
    </svg>
  );
}

export function ChatTurnCard({
  card,
  nowSec,
  onStop,
  onAnswer,
  quickAnswers,
  stopping = false,
}: {
  card: TurnCardState;
  nowSec?: number;
  onStop?: (turnId: string) => void;
  onAnswer?: (question: string) => void;
  /** The quick answers of the open question this card waits on. */
  quickAnswers?: { options: string[]; onPick: (index: number) => void };
  stopping?: boolean;
}) {
  const eff = effectiveStatus(card);
  const items = card.items || [];
  const doneCount = items.filter((it) => it.status === "done").length;
  const total = items.length;
  const openCount = total - doneCount;
  const now = nowSec ?? Math.floor(Date.now() / 1000);
  const elapsed = formatCardDuration((card.ended_at ?? now) - card.started_at);
  const stepCount = card.step_count ?? 0;
  const noun = stepCount === 1 ? "step" : "steps";

  let heading = card.title || "Working";
  let sub = "";
  let toneClass = "work";

  if (eff === "working") {
    toneClass = "work";
    if (total > 0) {
      heading = card.title || "Working";
      sub = `Working, ${doneCount} of ${total} done`;
    } else {
      heading = "Working";
      sub = `${stepCount} ${noun} so far`;
    }
  } else if (eff === "asked") {
    toneClass = "ask";
    heading = card.title || "Waiting for you";
    sub = "Asked you a question. The work goes on when you answer.";
  } else if (eff === "waiting") {
    toneClass = "ask";
    heading = card.title || "Waiting for you";
    sub = total > 0 ? `Waiting for your answer, ${doneCount} of ${total} done` : "Waiting for your answer";
  } else if (eff === "done") {
    toneClass = "ok";
    heading = card.title ? `Done: ${card.title}` : "Done";
    sub = total > 0 ? `${doneCount} of ${total} done, ${elapsed}` : `${stepCount} ${noun}, ${elapsed}`;
  } else if (eff === "partial") {
    toneClass = "work";
    heading =
      openCount === 1
        ? "Finished with one item open"
        : `Finished with ${openCount} items open`;
    sub = `${doneCount} of ${total} done, ${elapsed}`;
  } else {
    toneClass = "stop";
    heading = card.title ? `Stopped: ${card.title}` : "Stopped";
    const why =
      card.stop_reason === "restart"
        ? "A restart stopped it"
        : card.stop_reason === "ended"
          ? "It ended unexpectedly"
          : card.stopped_by
            ? `${card.stopped_by} stopped it`
            : "Stopped by request";
    sub = total > 0 ? `${why}, ${doneCount} of ${total} done` : `${why}, ${stepCount} ${noun}`;
  }

  const [start, end] = windowRange(items);
  const beforeAllDone = items.slice(0, start).every((it) => it.status === "done");
  const remaining = items.length - end;
  const ended = eff !== "working" && eff !== "waiting";

  return (
    <section
      className={`chat-card ${toneClass}`}
      data-testid="turn-card"
      data-turn-id={card.turn_id}
      data-status={eff}
      aria-label={heading}
    >
      <h3>{heading}</h3>
      <p className="chat-card-sub">{sub}</p>

      {total > 0 && (
        <ol className="chat-card-list">
          {start > 0 && (
            <li className="chat-card-more">
              {start} {beforeAllDone ? "done" : "earlier"} before these
            </li>
          )}
          {items.slice(start, end).map((item, idx) => {
            const cls =
              item.status === "active" && !ended
                ? "now"
                : item.status === "done"
                  ? "done"
                  : item.status === "failed"
                    ? "failed"
                    : "todo";
            const dur =
              item.status === "done" &&
              item.started_at != null &&
              item.ended_at != null &&
              item.ended_at >= item.started_at
                ? formatCardDuration(item.ended_at - item.started_at)
                : "";
            return (
              <li key={start + idx} className={cls}>
                <StepIcon status={item.status === "active" && ended ? "pending" : item.status} />
                <span>
                  {item.text}
                  {item.status === "failed" && item.note ? ` · ${item.note}` : ""}
                </span>
                {dur ? <em>{dur}</em> : null}
              </li>
            );
          })}
          {remaining > 0 && (
            <li className="chat-card-more">{remaining} more after these</li>
          )}
        </ol>
      )}

      {eff === "working" && card.last_step && (
        <p className="chat-card-last">{card.last_step}</p>
      )}

      {(eff === "waiting" || eff === "asked") && card.question && (
        <blockquote className="chat-card-q">{card.question}</blockquote>
      )}

      {eff === "working" && onStop && (
        <div className="chat-card-acts">
          <button
            type="button"
            className="chat-btn"
            disabled={stopping}
            onClick={() => onStop(card.turn_id)}
          >
            {stopping ? "Stopping…" : "Stop"}
          </button>
        </div>
      )}

      {(eff === "waiting" || eff === "asked") && onAnswer && (
        <div className="chat-card-acts">
          {quickAnswers?.options.map((option, index) => (
            <button key={index} type="button" className="chat-btn" onClick={() => quickAnswers.onPick(index)}>
              {option}
            </button>
          ))}
          <button
            type="button"
            className="chat-btn main"
            onClick={() => onAnswer(card.question || "")}
          >
            Answer…
          </button>
        </div>
      )}
    </section>
  );
}
