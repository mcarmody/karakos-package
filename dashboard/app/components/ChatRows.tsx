"use client";

/** The rows of the log: messages, turn cards and open questions, Discord-like. */

import React from "react";
import { AgentAvatar, PersonAvatar } from "@/app/components/ChatAvatars";
import { ChatTurnCard } from "@/app/components/ChatTurnCard";
import { DiscordMarkdown, type MentionNames } from "@/lib/discordMarkdown";
import { fenceTables, type HistoryItem, type OpenAsk } from "@/lib/chatItems";
import { dayLabel, formatTimeLabel, parseUtcTs } from "@/lib/chatMirror";

const GROUP_WINDOW_MS = 5 * 60 * 1000;
/** A send with no answer this long is shown as not in Discord yet. */
const SLOW_SEND_MS = 15 * 1000;

export interface RowContext {
  me: { name: string; id: string };
  label: (agent: string | undefined) => string;
  isRestarting: (agent: string | undefined) => boolean;
  mentions: MentionNames;
  outage: boolean;
  stoppingTurn: string | null;
  onStop: (turnId: string) => void;
  onAnswerCard: (agent: string, question: string) => void;
  onQuickAnswer: (ask: OpenAsk, index: number) => void;
  onAnswerAsk: (ask: OpenAsk) => void;
  onRetry: (item: HistoryItem) => void;
}

const isOwn = (item: HistoryItem, me: RowContext["me"]) =>
  item.authorId && item.authorId !== "0" && me.id !== "0"
    ? item.authorId === me.id
    : !item.author || item.author === me.name;

function UnderMessage({ item, ctx }: { item: HistoryItem; ctx: RowContext }) {
  if (item.role !== "user") {
    if (item.status === "failed") {
      return <p className="chat-wait">Not in Discord. {item.failReason}</p>;
    }
    if (item.status === "pending_discord") return <p className="chat-wait">Only here so far</p>;
    if (item.processed === 3) return <p className="chat-wait">Stopped with an error.</p>;
    if (item.processed === 4) return <p className="chat-wait">Skipped.</p>;
    return null;
  }
  if (item.status === "failed") {
    return (
      <div className="chat-fail">
        <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 8v5M12 16.5h.01M12 3a9 9 0 100 18 9 9 0 000-18z" />
        </svg>
        <span>Not sent.{item.failReason ? ` ${item.failReason}` : ""}</span>
        <button type="button" className="chat-btn bare" onClick={() => ctx.onRetry(item)}>
          Try again
        </button>
      </div>
    );
  }
  if (item.processed === 0 && item.agent && ctx.isRestarting(item.agent)) {
    return <p className="chat-wait">Waiting. {ctx.label(item.agent)} reads it after the restart.</p>;
  }
  const slow =
    item.status === "sending" && Date.now() - parseUtcTs(item.ts).getTime() > SLOW_SEND_MS;
  if (item.status === "pending_discord" || slow || (item.status === "sending" && ctx.outage)) {
    return <p className="chat-wait">Only here so far</p>;
  }
  return null;
}

function AskBox({ ask, ctx }: { ask: OpenAsk; ctx: RowContext }) {
  return (
    <section className="chat-card ask" aria-label="Question for you">
      <blockquote className="chat-card-q">{ask.question}</blockquote>
      <div className="chat-card-acts">
        {ask.options.map((option, index) => (
          <button key={index} type="button" className="chat-btn" onClick={() => ctx.onQuickAnswer(ask, index)}>
            {option}
          </button>
        ))}
        <button type="button" className="chat-btn main" onClick={() => ctx.onAnswerAsk(ask)}>
          Answer…
        </button>
      </div>
    </section>
  );
}

/** The open questions a waiting card already shows, by the card's row id. */
function questionsOnCards(items: HistoryItem[]): Map<string, HistoryItem> {
  const found = new Map<string, HistoryItem>();
  const taken = new Set<string>();
  for (const item of items) {
    const card = item.card;
    if (!card?.question || (card.status !== "waiting" && card.status !== "asked")) continue;
    const match = items.find(
      (i) =>
        i.ask &&
        !taken.has(i.messageId) &&
        i.ask.agent === (item.agent ?? card.agent) &&
        i.ask.question === card.question
    );
    if (!match) continue;
    taken.add(match.messageId);
    found.set(item.messageId, match);
  }
  return found;
}

function Body({ item, asked, ctx }: { item: HistoryItem; asked?: OpenAsk; ctx: RowContext }) {
  if (item.kind === "card" && item.card) {
    const card = item.card;
    return (
      <ChatTurnCard
        card={card}
        onStop={ctx.onStop}
        onAnswer={(question) =>
          asked ? ctx.onAnswerAsk(asked) : ctx.onAnswerCard(item.agent ?? card.agent, question)
        }
        quickAnswers={
          asked && { options: asked.options, onPick: (index) => ctx.onQuickAnswer(asked, index) }
        }
        stopping={ctx.stoppingTurn === card.turn_id}
      />
    );
  }
  if (item.kind === "ask" && item.ask) return <AskBox ask={item.ask} ctx={ctx} />;
  return (
    <>
      {item.replyToAuthor && (
        <div className="chat-reply">
          <b>{item.replyToAuthor}</b>
          <span>{item.replyToPreview}</span>
        </div>
      )}
      {item.role === "assistant" && item.processed === 2 && !item.deleted && !item.content && !item.attachments?.length && (
        <p className="chat-wait">Read it. Nothing to add.</p>
      )}
      {item.deleted ? (
        <p className="chat-deleted">Message deleted.</p>
      ) : (
        <>
          {item.content && (
            <div>
              <DiscordMarkdown content={fenceTables(item.content)} mentions={ctx.mentions} />
              {item.editedAt && <span className="chat-edited">(edited)</span>}
            </div>
          )}
          {item.attachments?.map((att, i) =>
            att.content_type?.startsWith("image/") && att.content_type !== "image/svg+xml" ? (
              <a key={i} href={att.url} target="_blank" rel="noopener noreferrer">
                <img className="chat-att-img" src={att.url} alt={att.filename} />
              </a>
            ) : (
              <a key={i} className="chat-att-file" href={att.url} download={att.filename}>
                {att.filename}
              </a>
            )
          )}
        </>
      )}
      {item.reactions && item.reactions.length > 0 && (
        <div className="chat-rx">
          {item.reactions.map((r) => (
            <span key={r.emoji}>
              {r.emoji} {r.count}
            </span>
          ))}
        </div>
      )}
      <UnderMessage item={item} ctx={ctx} />
    </>
  );
}

export function ChatRows({ items, ctx }: { items: HistoryItem[]; ctx: RowContext }) {
  let day = "";
  let previous = "";
  let previousAt = 0;
  const onCards = questionsOnCards(items);
  const folded = new Set([...onCards.values()].map((i) => i.messageId));
  return (
    <>
      {items.filter((item) => !folded.has(item.messageId)).map((item) => {
        const label = dayLabel(item.ts);
        const newDay = Boolean(label) && label !== day;
        if (newDay) day = label;

        const agentRow = item.role === "assistant" && Boolean(item.agent);
        const author = agentRow
          ? ctx.label(item.agent)
          : item.author || (item.role === "assistant" ? "Agent" : ctx.me.name);
        const app = agentRow || Boolean(item.isBot);
        const at = parseUtcTs(item.ts).getTime();
        const grouped =
          !newDay &&
          !item.replyToAuthor &&
          item.kind === "message" &&
          author === previous &&
          at - previousAt < GROUP_WINDOW_MS;
        previous = author;
        previousAt = at;

        return (
          <React.Fragment key={item.messageId}>
            {newDay && <div className="chat-day">{label}</div>}
            <article className={`chat-msg${grouped ? " more" : ""}`} data-message-id={item.messageId}>
              {!grouped &&
                (app ? <AgentAvatar /> : <PersonAvatar name={author} own={isOwn(item, ctx.me)} />)}
              {!grouped && (
                <div className="chat-who">
                  <b>{author}</b>
                  {app && <span className="chat-app-tag">APP</span>}
                  <time dateTime={item.ts}>{formatTimeLabel(item.ts)}</time>
                </div>
              )}
              <div className="chat-body">
                <Body item={item} asked={onCards.get(item.messageId)?.ask} ctx={ctx} />
              </div>
            </article>
          </React.Fragment>
        );
      })}
    </>
  );
}
