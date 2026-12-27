"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { DiscordMarkdown, type MentionNames } from "@/lib/discordMarkdown";
import { ChatTurnCard } from "@/app/components/ChatTurnCard";
import { isAtBottom, shouldFollow } from "@/lib/chatScroll";
import {
  dayLabel,
  formatTimeLabel,
  parseUtcTs,
  type ChannelInfo,
  type ChatReaction,
  type TurnCardState,
} from "@/lib/chatMirror";
import "@/app/chat/chat.css";

export interface MirrorMessage {
  role: "user" | "assistant";
  content: string;
  ts: string;
  messageId: string;
  author?: string;
  authorId?: string;
  isBot?: boolean;
  source?: "discord" | "dashboard" | "agent";
  channel?: string;
  channelId?: string;
  status?: "sent" | "pending_discord" | "failed";
  replyToId?: string;
  replyToAuthor?: string;
  replyToPreview?: string;
  reactions?: ChatReaction[];
  editedAt?: string;
  deleted?: boolean;
  attachments?: Array<{
    id?: string;
    filename: string;
    size: number;
    content_type: string;
    url: string;
  }>;
  card?: TurnCardState;
  errorText?: string;
}

export interface ChatViewProps {
  initialChannels?: ChannelInfo[];
  initialMessages?: MirrorMessage[];
  initialCard?: TurnCardState | null;
  initialOfflineSince?: string | null;
  initialMissingWebhookPerm?: boolean;
  initialHasMore?: boolean;
  initialStatusText?: string;
  initialPaused?: boolean;
  disablePolling?: boolean;
}

const GROUP_WINDOW_MS = 5 * 60 * 1000;
const POLL_MS = 3000;

function AgentMark() {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
      <path
        d="M12 3l3.2 6.8L22 12l-6.8 2.2L12 21l-3.2-6.8L2 12l6.8-2.2z"
        fill="currentColor"
      />
    </svg>
  );
}

function menuKeyHandler(
  e: React.KeyboardEvent,
  listRef: React.RefObject<HTMLDivElement | null>,
  onClose: () => void
) {
  const buttons = Array.from(
    listRef.current?.querySelectorAll<HTMLButtonElement>("button[role='menuitem']") ?? []
  );
  if (!buttons.length) {
    if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
    return;
  }
  const idx = buttons.indexOf(document.activeElement as HTMLButtonElement);
  if (e.key === "Escape") {
    e.preventDefault();
    onClose();
  } else if (e.key === "ArrowDown") {
    e.preventDefault();
    buttons[(idx + 1) % buttons.length].focus();
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    buttons[(idx - 1 + buttons.length) % buttons.length].focus();
  } else if (e.key === "Home") {
    e.preventDefault();
    buttons[0].focus();
  } else if (e.key === "End") {
    e.preventDefault();
    buttons[buttons.length - 1].focus();
  }
}

export default function ChatView({
  initialChannels,
  initialMessages,
  initialCard = null,
  initialOfflineSince = null,
  initialMissingWebhookPerm = false,
  initialHasMore = false,
  initialStatusText,
  initialPaused = false,
  disablePolling = false,
}: ChatViewProps) {
  const [channels, setChannels] = useState<ChannelInfo[]>(
    initialChannels && initialChannels.length
      ? initialChannels
      : [{ name: "general", id: "", default_agent: "", description: "Shared channel" }]
  );
  const [activeChannelName, setActiveChannelName] = useState<string>(
    initialChannels?.[0]?.name || "general"
  );
  const [messages, setMessages] = useState<MirrorMessage[]>(initialMessages ?? []);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState<boolean>(initialHasMore);
  const [loadingOlder, setLoadingOlder] = useState<boolean>(false);
  const [card, setCard] = useState<TurnCardState | null>(initialCard);
  const [stoppingCard, setStoppingCard] = useState<boolean>(false);
  const [offlineSince, setOfflineSince] = useState<string | null>(initialOfflineSince);
  const [missingWebhookPerm, setMissingWebhookPerm] = useState<boolean>(
    initialMissingWebhookPerm
  );
  const [missingWebhookMsg, setMissingWebhookMsg] = useState<string>(
    "Posting under the bot name because it lacks Manage Webhooks. Add Manage Webhooks in Discord server settings (or re-invite the bot) so your messages post under your name."
  );
  const [paused, setPaused] = useState<boolean>(initialPaused);
  const [draft, setDraft] = useState<string>("");
  const [sending, setSending] = useState<boolean>(false);
  const [chanMenuOpen, setChanMenuOpen] = useState<boolean>(false);
  const [sessionMenuOpen, setSessionMenuOpen] = useState<boolean>(false);

  const logRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const chanMenuRef = useRef<HTMLDivElement | null>(null);
  const sessionMenuRef = useRef<HTMLDivElement | null>(null);
  const chanBtnRef = useRef<HTMLButtonElement | null>(null);
  const sessionBtnRef = useRef<HTMLButtonElement | null>(null);
  const wasAtBottomRef = useRef<boolean>(true);
  const [hasOverflow, setHasOverflow] = useState<boolean>(false);

  const activeChannel = useMemo(
    () => channels.find((c) => c.name === activeChannelName) ?? channels[0],
    [channels, activeChannelName]
  );

  const agentDisplayName = useMemo(() => {
    const raw = activeChannel?.default_agent || "Assistant";
    return raw.charAt(0).toUpperCase() + raw.slice(1);
  }, [activeChannel]);

  const mentions = useMemo<MentionNames>(() => {
    const users: Record<string, string> = {};
    const chMap: Record<string, string> = {};
    for (const c of channels) {
      if (c.id) chMap[c.id] = c.name;
    }
    for (const m of messages) {
      if (m.authorId && m.authorId !== "0" && m.author) {
        users[m.authorId] = m.author;
      }
    }
    return { users, channels: chMap };
  }, [channels, messages]);

  const statusText = useMemo(() => {
    if (initialStatusText) return initialStatusText;
    if (offlineSince) return "Discord is out of reach";
    if (paused) return `${agentDisplayName} is paused`;
    if (card && card.status === "working") return `${agentDisplayName} is working`;
    return `${agentDisplayName} is here`;
  }, [initialStatusText, offlineSince, paused, agentDisplayName, card]);

  const isStatusOff = Boolean(offlineSince || paused || initialStatusText?.includes("restarting"));

  const scrollToBottom = useCallback((force = false) => {
    const el = logRef.current;
    if (!el) return;
    const overflow = el.scrollHeight > el.clientHeight + 2;
    setHasOverflow(overflow);
    if (shouldFollow({ atBottom: wasAtBottomRef.current, forced: force, lastIsUser: false })) {
      el.scrollTop = el.scrollHeight;
      wasAtBottomRef.current = true;
    }
  }, []);

  const handleLogScroll = useCallback(() => {
    const el = logRef.current;
    if (!el) return;
    wasAtBottomRef.current = isAtBottom({
      scrollTop: el.scrollTop,
      clientHeight: el.clientHeight,
      scrollHeight: el.scrollHeight,
    });
  }, []);

  const fetchChannels = useCallback(async () => {
    try {
      const res = await fetch("/api/chat/channels");
      if (!res.ok) return;
      const data = await res.json();
      if (Array.isArray(data.channels) && data.channels.length > 0) {
        setChannels(data.channels);
        if (data.channels.some((c: ChannelInfo) => c.missing_manage_webhooks)) {
          setMissingWebhookPerm(true);
        }
      }
      if (data.webhook_missing_perm_message) {
        setMissingWebhookMsg(String(data.webhook_missing_perm_message));
      }
      if (data.discord_outage_since) {
        const d = new Date(Number(data.discord_outage_since) * 1000);
        setOfflineSince(
          d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).toLowerCase()
        );
      } else {
        setOfflineSince(null);
      }
    } catch {
      // keep existing state
    }
  }, []);

  const fetchHistory = useCallback(
    async (cursor?: string | null) => {
      if (!activeChannel) return;
      const qs = new URLSearchParams({ channel: activeChannel.name, limit: "50" });
      if (activeChannel.id) qs.set("channel_id", activeChannel.id);
      if (activeChannel.default_agent) qs.set("agent", activeChannel.default_agent);
      if (cursor) qs.set("cursor", cursor);
      const res = await fetch(`/api/chat/history?${qs.toString()}`);
      if (!res.ok) return;
      const data = await res.json();
      const incoming: MirrorMessage[] = Array.isArray(data.messages) ? data.messages : [];
      if (cursor) {
        setMessages((prev) => {
          const seen = new Set(prev.map((m) => `${m.role}:${m.messageId}`));
          const prepended = incoming.filter((m) => !seen.has(`${m.role}:${m.messageId}`));
          return [...prepended, ...prev];
        });
      } else {
        setMessages((prev) => {
          // Keep optimistic failed/pending messages that the server hasn't returned yet.
          const serverIds = new Set(incoming.map((m) => m.messageId));
          const pendingLocal = prev.filter(
            (m) => m.status === "failed" && !serverIds.has(m.messageId)
          );
          return [...incoming, ...pendingLocal];
        });
      }
      if (typeof data.hasMore === "boolean") setHasMore(data.hasMore);
      if (data.nextCursor !== undefined) setNextCursor(data.nextCursor);
    },
    [activeChannel]
  );

  const fetchTurnCard = useCallback(async () => {
    if (!activeChannel) return;
    const qs = new URLSearchParams();
    if (activeChannel.default_agent) qs.set("agent", activeChannel.default_agent);
    if (activeChannel.id) qs.set("channel_id", activeChannel.id);
    try {
      const res = await fetch(`/api/chat/turn-card?${qs.toString()}`);
      if (!res.ok) return;
      const data = await res.json();
      if (data.card !== undefined) setCard(data.card);
    } catch {
      // ignore
    }
  }, [activeChannel]);

  useEffect(() => {
    if (disablePolling) return;
    void fetchChannels();
    void fetchHistory();
    void fetchTurnCard();
    const handle = setInterval(() => {
      void fetchHistory();
      void fetchTurnCard();
    }, POLL_MS);
    return () => clearInterval(handle);
  }, [disablePolling, fetchChannels, fetchHistory, fetchTurnCard]);

  useEffect(() => {
    scrollToBottom(false);
  }, [messages.length, card?.status, scrollToBottom]);

  // Focus first item when opening a menu via keyboard or click.
  useEffect(() => {
    if (chanMenuOpen) {
      chanMenuRef.current?.querySelector<HTMLButtonElement>("button[role='menuitem']")?.focus();
    }
  }, [chanMenuOpen]);

  useEffect(() => {
    if (sessionMenuOpen) {
      sessionMenuRef.current?.querySelector<HTMLButtonElement>("button[role='menuitem']")?.focus();
    }
  }, [sessionMenuOpen]);

  const sendMessage = useCallback(
    async (text: string, retryId?: string) => {
      const trimmed = text.trim();
      if (!trimmed || sending) return;
      const tempId = retryId || `local-${Date.now()}`;
      setSending(true);
      wasAtBottomRef.current = true;

      setMessages((prev) => {
        const filtered = retryId ? prev.filter((m) => m.messageId !== retryId) : prev;
        return [
          ...filtered,
          {
            role: "user",
            content: trimmed,
            ts: new Date().toISOString().replace("T", " ").slice(0, 19),
            messageId: tempId,
            author: "You",
            source: "dashboard",
            channel: activeChannel?.name || "general",
            status: offlineSince ? "pending_discord" : "sent",
          },
        ];
      });
      if (!retryId) setDraft("");

      try {
        const res = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            agent: activeChannel?.default_agent || "main",
            channel: activeChannel?.name || "general",
            channel_id: activeChannel?.id || "0",
            mirror_to_discord: Boolean(activeChannel?.id && activeChannel.id !== "0"),
            content: trimmed,
          }),
        });
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        const data = await res.json();
        if (data.missing_manage_webhooks) {
          setMissingWebhookPerm(true);
        }
        setMessages((prev) =>
          prev.map((m) =>
            m.messageId === tempId
              ? {
                  ...m,
                  messageId: data.message_id || tempId,
                  status: data.discord_status === "pending_discord" ? "pending_discord" : "sent",
                }
              : m
          )
        );
      } catch {
        setMessages((prev) =>
          prev.map((m) =>
            m.messageId === tempId ? { ...m, status: "failed", errorText: "Not sent." } : m
          )
        );
      } finally {
        setSending(false);
      }
    },
    [activeChannel, offlineSince, sending]
  );

  const handleStopCard = useCallback(
    async (turnId: string) => {
      setStoppingCard(true);
      try {
        await fetch("/api/chat/turn-card/stop", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            turn_id: turnId,
            agent: card?.agent || activeChannel?.default_agent || "",
          }),
        });
      } finally {
        setStoppingCard(false);
        void fetchTurnCard();
      }
    },
    [activeChannel, card, fetchTurnCard]
  );

  const handleSessionAction = useCallback(
    async (action: "reload" | "clear" | "pause") => {
      setSessionMenuOpen(false);
      sessionBtnRef.current?.focus();
      const agent = activeChannel?.default_agent;
      if (action === "reload") {
        await fetchHistory();
        await fetchTurnCard();
        return;
      }
      if (!agent) return;
      if (action === "clear") {
        await fetch(`/api/agents/${encodeURIComponent(agent)}/reset`, { method: "POST" });
        await fetchHistory();
      } else if (action === "pause") {
        const endpoint = paused ? "resume" : "pause";
        await fetch(`/api/agents/${encodeURIComponent(agent)}/${endpoint}`, { method: "POST" });
        setPaused(!paused);
      }
    },
    [activeChannel, fetchHistory, fetchTurnCard, paused]
  );

  const handleLoadOlder = useCallback(async () => {
    if (loadingOlder || !hasMore) return;
    setLoadingOlder(true);
    try {
      await fetchHistory(nextCursor);
    } finally {
      setLoadingOlder(false);
    }
  }, [fetchHistory, hasMore, loadingOlder, nextCursor]);

  const handleAnswerPrompt = useCallback(() => {
    inputRef.current?.focus();
  }, []);

  // Build rows with day lines and Discord-style sender grouping.
  const rows: React.ReactNode[] = [];
  let prevDay = "";
  let prevAuthor = "";
  let prevTs = 0;

  messages.forEach((m, i) => {
    const label = dayLabel(m.ts);
    const showDay = Boolean(label && label !== prevDay);
    if (showDay) prevDay = label;

    const author = m.author || (m.role === "assistant" ? agentDisplayName : "Owner");
    const isBot = Boolean(m.isBot || m.role === "assistant");
    const tsMs = parseUtcTs(m.ts).getTime();
    const canGroup =
      !showDay &&
      !m.replyToAuthor &&
      author === prevAuthor &&
      !Number.isNaN(tsMs) &&
      !Number.isNaN(prevTs) &&
      tsMs - prevTs < GROUP_WINDOW_MS;

    prevAuthor = author;
    prevTs = tsMs;

    if (showDay) {
      rows.push(
        <div key={`day-${m.messageId}-${i}`} className="chat-day">
          {label}
        </div>
      );
    }

    const avatarClass = isBot
      ? "chat-av agent"
      : author.charCodeAt(0) % 2 === 0
        ? "chat-av"
        : "chat-av alt";

    rows.push(
      <article
        key={`${m.role}-${m.messageId}-${i}`}
        className={`chat-msg ${canGroup ? "more" : ""}`}
        data-message-id={m.messageId}
      >
        {!canGroup && (
          <span className={avatarClass} aria-hidden="true">
            {isBot ? <AgentMark /> : author.charAt(0).toUpperCase()}
          </span>
        )}
        {!canGroup && (
          <div className="chat-who">
            <b>{author}</b>
            {isBot && <span className="chat-app-tag">APP</span>}
            <time dateTime={m.ts}>{formatTimeLabel(m.ts)}</time>
          </div>
        )}
        <div className="chat-body">
          {m.replyToAuthor && (
            <div className="chat-reply">
              <b>{m.replyToAuthor}</b>
              <span>{m.replyToPreview || ""}</span>
            </div>
          )}

          {m.deleted ? (
            <p className="chat-deleted">Message deleted.</p>
          ) : (
            <>
              {m.content && (
                <div>
                  <DiscordMarkdown content={m.content} mentions={mentions} />
                  {m.editedAt && <span className="chat-edited">(edited)</span>}
                </div>
              )}
              {m.card && (
                <ChatTurnCard
                  card={m.card}
                  onStop={handleStopCard}
                  onAnswer={handleAnswerPrompt}
                  stopping={stoppingCard}
                />
              )}
              {m.attachments?.map((att, aIdx) =>
                att.content_type?.startsWith("image/") && att.content_type !== "image/svg+xml" ? (
                  <img
                    key={aIdx}
                    className="chat-att-img"
                    src={att.url}
                    alt={att.filename}
                  />
                ) : (
                  <a
                    key={aIdx}
                    className="chat-att-file"
                    href={att.url}
                    download={att.filename}
                  >
                    {att.filename}
                  </a>
                )
              )}
            </>
          )}

          {m.reactions && m.reactions.length > 0 && (
            <div className="chat-rx">
              {m.reactions.map((rx, rIdx) => (
                <span key={rIdx}>
                  {rx.emoji} {rx.count}
                </span>
              ))}
            </div>
          )}

          {m.status === "pending_discord" && (
            <p className="chat-wait">Only here so far</p>
          )}

          {m.status === "failed" && (
            <div className="chat-fail">
              <span>{m.errorText || "Not sent."}</span>
              <button
                type="button"
                className="chat-btn bare"
                onClick={() => void sendMessage(m.content, m.messageId)}
              >
                Try again
              </button>
            </div>
          )}
        </div>
      </article>
    );
  });

  // Live floating turn card for the current turn if not already embedded on a row.
  const cardEmbedded = card && messages.some((m) => m.card?.turn_id === card.turn_id);

  return (
    <div className="chat-view" data-testid="chat-view">
      <header className="chat-top">
        <button
          ref={chanBtnRef}
          type="button"
          className="chat-chan-btn"
          aria-haspopup="menu"
          aria-expanded={chanMenuOpen}
          onClick={() => {
            setSessionMenuOpen(false);
            setChanMenuOpen((v) => !v);
          }}
        >
          <span className="hash">#</span>
          {activeChannel?.name || "general"}
          <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 9l6 6 6-6" />
          </svg>
        </button>

        {chanMenuOpen && (
          <div
            ref={chanMenuRef}
            className="chat-menu"
            role="menu"
            aria-label="Channels"
            onKeyDown={(e) =>
              menuKeyHandler(e, chanMenuRef, () => {
                setChanMenuOpen(false);
                chanBtnRef.current?.focus();
              })
            }
          >
            {channels.map((ch) => (
              <button
                key={ch.name}
                type="button"
                role="menuitem"
                className={ch.name === activeChannel?.name ? "on" : ""}
                onClick={() => {
                  setActiveChannelName(ch.name);
                  setChanMenuOpen(false);
                  chanBtnRef.current?.focus();
                  setNextCursor(null);
                  setMessages([]);
                }}
              >
                <b>#{ch.name}</b>
                {ch.description ? <small>{ch.description}</small> : null}
              </button>
            ))}
          </div>
        )}

        <span className="chat-status">
          <span className={`chat-dot ${isStatusOff ? "off" : ""}`} />
          {statusText}
        </span>

        <button
          ref={sessionBtnRef}
          type="button"
          className="chat-ib"
          aria-label="Session: reload, clear, pause"
          aria-haspopup="menu"
          aria-expanded={sessionMenuOpen}
          onClick={() => {
            setChanMenuOpen(false);
            setSessionMenuOpen((v) => !v);
          }}
        >
          <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M5 12v.01M12 12v.01M19 12v.01" strokeWidth="3.4" />
          </svg>
        </button>

        {sessionMenuOpen && (
          <div
            ref={sessionMenuRef}
            className="chat-menu right"
            role="menu"
            aria-label="Session actions"
            onKeyDown={(e) =>
              menuKeyHandler(e, sessionMenuRef, () => {
                setSessionMenuOpen(false);
                sessionBtnRef.current?.focus();
              })
            }
          >
            <button type="button" role="menuitem" onClick={() => void handleSessionAction("reload")}>
              <b>Reload</b>
            </button>
            <button type="button" role="menuitem" onClick={() => void handleSessionAction("clear")}>
              <b>Clear</b>
            </button>
            <button type="button" role="menuitem" onClick={() => void handleSessionAction("pause")}>
              <b>{paused ? "Resume" : "Pause"}</b>
            </button>
          </div>
        )}
      </header>

      {offlineSince && (
        <div className="chat-banner" role="status">
          <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z" />
          </svg>
          <span>
            Discord is out of reach since {offlineSince}. You can go on here.{" "}
            {agentDisplayName} answers, and Discord gets these messages when it is back.
          </span>
        </div>
      )}

      {missingWebhookPerm && (
        <p className="chat-perm-line" role="note">
          {missingWebhookMsg}
        </p>
      )}

      <div
        ref={logRef}
        className={`chat-log ${hasOverflow ? "has-overflow" : ""}`}
        onScroll={handleLogScroll}
      >
        {hasMore && (
          <button
            type="button"
            className="chat-btn bare chat-older"
            disabled={loadingOlder}
            onClick={() => void handleLoadOlder()}
          >
            {loadingOlder ? "Loading older messages…" : "Load older messages"}
          </button>
        )}

        {rows}

        {card && !cardEmbedded && (
          <article className="chat-msg">
            <span className="chat-av agent" aria-hidden="true">
              <AgentMark />
            </span>
            <div className="chat-who">
              <b>{agentDisplayName}</b>
              <span className="chat-app-tag">APP</span>
              <time>{formatTimeLabel(new Date(card.started_at * 1000).toISOString())}</time>
            </div>
            <div className="chat-body">
              <ChatTurnCard
                card={card}
                onStop={handleStopCard}
                onAnswer={handleAnswerPrompt}
                stopping={stoppingCard}
              />
            </div>
          </article>
        )}
      </div>

      <form
        className="chat-box"
        onSubmit={(e) => {
          e.preventDefault();
          void sendMessage(draft);
        }}
      >
        <div className="chat-compose">
          <button type="button" className="chat-ib" aria-label="Add a file">
            <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
          <input
            ref={inputRef}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={`Message #${activeChannel?.name || "general"}`}
            aria-label={`Message #${activeChannel?.name || "general"}`}
          />
          <button
            type="submit"
            className="chat-send"
            aria-label="Send"
            disabled={sending || !draft.trim()}
          >
            <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 19V6M6 11l6-6 6 6" />
            </svg>
          </button>
        </div>
      </form>
    </div>
  );
}
