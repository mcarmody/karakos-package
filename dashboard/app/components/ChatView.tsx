"use client";

/**
 * The /chat page: one channel at a time, as Discord shows it, with the state of
 * the agent behind it. Everything live is read with one poll.
 */

import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ChatComposer, type Upload } from "@/app/components/ChatComposer";
import { ChatMenu } from "@/app/components/ChatMenu";
import { ChatRows, type RowContext } from "@/app/components/ChatRows";
import ConversationMetricsBadge from "@/app/components/ConversationMetricsBadge";
import type { MentionNames } from "@/lib/discordMarkdown";
import { mergeNewest, mergeOlder, sqlTime, type HistoryItem, type OpenAsk } from "@/lib/chatItems";
import type { ChatAttachment } from "@/lib/chatMessage";
import type { TurnCardState } from "@/lib/chatMirror";
import { isAtBottom } from "@/lib/chatScroll";
import { followAnswer, type LiveAnswer } from "@/lib/chatStream";
import type { ChatOverview } from "@/lib/visibleChannels";
import "@/app/chat/chat.css";

const POLL_MS = 3000;
const MAX_FILES = 8;

type Overview = ChatOverview & { me: { name: string; id: string } };

interface Loaded {
  channel: string;
  items: HistoryItem[];
  /** Where "Load older" goes on from: the oldest page held. */
  cursor: string | null;
  hasMore: boolean;
}

/** A message of ours the server's history does not hold yet. */
interface Outgoing {
  channel: string;
  item: HistoryItem;
  attachments: ChatAttachment[];
  interrupt: boolean;
}

interface Answering {
  question: string;
  ask?: OpenAsk;
}

const NOTHING: Loaded = { channel: "", items: [], cursor: null, hasMore: false };

async function readJson(res: Response): Promise<Record<string, any>> {
  return res.json().catch(() => ({}));
}

function postJson(url: string, body?: unknown): Promise<Response> {
  return fetch(url, {
    method: "POST",
    ...(body === undefined
      ? {}
      : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
}

export default function ChatView() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  const [selected, setSelected] = useState("");
  const [loaded, setLoaded] = useState<Loaded>(NOTHING);
  const [liveCard, setLiveCard] = useState<TurnCardState | null>(null);
  const [outgoing, setOutgoing] = useState<Outgoing[]>([]);
  const [live, setLive] = useState<Record<string, LiveAnswer>>({});
  const [draft, setDraft] = useState("");
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [answering, setAnswering] = useState<Answering | null>(null);
  const [busyPrompt, setBusyPrompt] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [menu, setMenu] = useState<"channels" | "session" | null>(null);
  const [notice, setNotice] = useState("");
  const [sending, setSending] = useState(false);
  const [stoppingTurn, setStoppingTurn] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [atBottom, setAtBottom] = useState(true);
  const [hasOverflow, setHasOverflow] = useState(false);

  const logRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const channelBtn = useRef<HTMLButtonElement | null>(null);
  const sessionBtn = useRef<HTMLButtonElement | null>(null);
  const selectedRef = useRef("");
  const atBottomRef = useRef(true);
  /** Height before an older page went in, to keep the reader's place. */
  const heightBefore = useRef<number | null>(null);
  const followers = useRef(new Map<string, () => void>());
  const polling = useRef(false);

  const channel = overview?.channels.find((c) => c.id === selected) ?? overview?.channels[0];
  const channelId = channel?.id ?? "";
  const agentName = channel?.default_agent ?? "";
  const agent = overview?.agents.find((a) => a.name === agentName);
  const label = useCallback(
    (name: string | undefined) =>
      overview?.agents.find((a) => a.name === name)?.label || name || "The agent",
    [overview]
  );
  const name = label(agentName || undefined);

  // ── Reading ────────────────────────────────────────────────────────────

  const applyNewest = useCallback((id: string, data: Record<string, any>) => {
    const page: HistoryItem[] = Array.isArray(data.messages) ? data.messages : [];
    const hasMore = Boolean(data.hasMore);
    setLoaded((prev) => {
      const fresh = { channel: id, items: page, cursor: data.nextCursor ?? null, hasMore };
      if (prev.channel !== id) return fresh;
      const { items, reset } = mergeNewest(prev.items, page, hasMore);
      if (reset || !hasMore || !prev.items.length) return fresh;
      return { ...prev, items };
    });
  }, []);

  const poll = useCallback(async () => {
    if (polling.current) return;
    polling.current = true;
    try {
      const res = await fetch("/api/chat/channels");
      if (!res.ok) {
        setUnreachable(true);
        return;
      }
      const next = (await res.json()) as Overview;
      setOverview(next);
      setUnreachable(false);

      const target =
        next.channels.find((c) => c.id === selectedRef.current) ?? next.channels[0];
      if (!target) return;
      selectedRef.current = target.id;
      const id = encodeURIComponent(target.id);
      const [history, card] = await Promise.all([
        fetch(`/api/chat/history?channel_id=${id}&limit=50`),
        fetch(`/api/chat/turn-card?channel_id=${id}`),
      ]);
      const historyData = history.ok ? await history.json() : null;
      const cardData = card.ok ? await card.json() : null;
      if (selectedRef.current !== target.id) return; // the reader moved on
      if (historyData) applyNewest(target.id, historyData);
      if (cardData) setLiveCard(cardData.card ?? null);
    } catch {
      setUnreachable(true);
    } finally {
      polling.current = false;
    }
  }, [applyNewest]);

  useEffect(() => {
    void poll();
    const handle = setInterval(() => void poll(), POLL_MS);
    return () => clearInterval(handle);
  }, [poll]);

  const loadOlder = async () => {
    if (!loaded.cursor || loadingOlder) return;
    const id = loaded.channel;
    setLoadingOlder(true);
    try {
      const qs = new URLSearchParams({ channel_id: id, limit: "50", cursor: loaded.cursor });
      const res = await fetch(`/api/chat/history?${qs}`);
      if (!res.ok) throw new Error();
      const data = await res.json();
      heightBefore.current = logRef.current?.scrollHeight ?? null;
      setLoaded((prev) =>
        prev.channel !== id
          ? prev
          : {
              channel: id,
              items: mergeOlder(prev.items, data.messages ?? []),
              cursor: data.nextCursor ?? null,
              hasMore: Boolean(data.hasMore),
            }
      );
    } catch {
      setNotice("Could not load older messages.");
    } finally {
      setLoadingOlder(false);
    }
  };

  // ── What the log shows ─────────────────────────────────────────────────

  const history = loaded.channel === channelId ? loaded.items : [];

  const pending = history.filter(
    (i) => i.role === "assistant" && i.queueId && (i.processed ?? 2) < 2
  );
  const pendingKey = pending.map((i) => i.queueId).join(" ");

  useEffect(() => {
    const wanted = new Set(pendingKey ? pendingKey.split(" ") : []);
    for (const [id, stop] of followers.current) {
      if (wanted.has(id)) continue;
      stop();
      followers.current.delete(id);
      setLive((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
    }
    for (const id of wanted) {
      if (followers.current.has(id)) continue;
      followers.current.set(
        id,
        followAnswer(
          id,
          (answer) => setLive((prev) => ({ ...prev, [id]: answer })),
          () => void poll()
        )
      );
    }
  }, [pendingKey, poll]);

  useEffect(
    () => () => {
      for (const stop of followers.current.values()) stop();
      followers.current.clear();
    },
    []
  );

  const items = useMemo(() => {
    const out: HistoryItem[] = [];
    for (const item of history) {
      if (item.kind === "card" && item.card && item.card.turn_id === liveCard?.turn_id) {
        out.push({ ...item, card: liveCard });
      } else if (item.role === "assistant" && item.queueId && (item.processed ?? 2) < 2) {
        const content = live[item.queueId]?.text || item.content;
        if (content) out.push({ ...item, content });
      } else {
        out.push(item);
      }
    }
    // A running turn whose card is not stored yet. A finished one stands only
    // at its own place in time.
    if (
      liveCard &&
      liveCard.channel_id === channelId &&
      (liveCard.status === "working" || liveCard.status === "waiting") &&
      !history.some((i) => i.card?.turn_id === liveCard.turn_id)
    ) {
      out.push({
        kind: "card",
        role: "assistant",
        content: "",
        ts: sqlTime(liveCard.started_at),
        messageId: `card:${liveCard.turn_id}`,
        agent: agentName,
        card: liveCard,
      });
    }
    const have = new Set(history.map((i) => i.messageId));
    for (const o of outgoing) {
      if (o.channel === channelId && !have.has(o.item.messageId)) out.push(o.item);
    }
    return out;
  }, [history, liveCard, live, outgoing, channelId, agentName]);

  // The poll holds a sent message now: forget our copy of it.
  useEffect(() => {
    const have = new Set(history.map((i) => i.messageId));
    setOutgoing((prev) =>
      prev.some((o) => have.has(o.item.messageId))
        ? prev.filter((o) => !have.has(o.item.messageId))
        : prev
    );
  }, [history]);

  const last = items[items.length - 1];
  useLayoutEffect(() => {
    const el = logRef.current;
    if (!el) return;
    setHasOverflow(el.scrollHeight > el.clientHeight + 2);
    if (heightBefore.current !== null) {
      el.scrollTop += el.scrollHeight - heightBefore.current;
      heightBefore.current = null;
    } else if (atBottomRef.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, [items.length, last?.content, last?.status, liveCard?.status, hasOverflow]);

  const onScroll = () => {
    const el = logRef.current;
    if (!el) return;
    atBottomRef.current = isAtBottom(el);
    setAtBottom(atBottomRef.current);
  };

  const jumpToLatest = () => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    atBottomRef.current = true;
    setAtBottom(true);
  };

  // ── Doing ──────────────────────────────────────────────────────────────

  const choose = (id: string) => {
    selectedRef.current = id;
    setSelected(id);
    setLoaded(NOTHING);
    setLiveCard(null);
    setAnswering(null);
    setUploads([]);
    setNotice("");
    setMenu(null);
    atBottomRef.current = true;
    setAtBottom(true);
    channelBtn.current?.focus();
    polling.current = false;
    void poll();
  };

  const post = async (out: Outgoing) => {
    const temporary = out.item.messageId;
    atBottomRef.current = true;
    setOutgoing((prev) => [...prev.filter((o) => o.item.messageId !== temporary), out]);
    setSending(true);
    const settle = (change: Partial<HistoryItem>) =>
      setOutgoing((prev) =>
        prev.map((o) =>
          o.item.messageId === temporary ? { ...o, item: { ...o.item, ...change } } : o
        )
      );
    try {
      const res = await postJson("/api/chat", {
        channel_id: out.channel,
        content: out.item.content,
        attachments: out.attachments,
        mentions_agent: out.interrupt,
      });
      const data = await readJson(res);
      if (!res.ok) {
        settle({ status: "failed", failReason: String(data.reason || data.error || "") });
        return;
      }
      settle({
        messageId: String(data.message_id || temporary),
        status: data.discord_status === "failed" ? "failed" : data.discord_status || "sent",
      });
      void poll();
    } catch {
      settle({ status: "failed", failReason: "The dashboard did not answer." });
    } finally {
      setSending(false);
    }
  };

  const compose = (content: string, interrupt: boolean) => {
    const attachments = uploads.flatMap((u) => (u.attachment ? [u.attachment] : []));
    setDraft("");
    setUploads([]);
    setNotice("");
    void post({
      channel: channelId,
      attachments,
      interrupt,
      item: {
        kind: "message",
        role: "user",
        content,
        ts: sqlTime(Date.now() / 1000),
        messageId: `local-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        agent: agentName,
        author: overview?.me.name,
        authorId: overview?.me.id,
        source: "dashboard",
        status: "sending",
        ...(attachments.length ? { attachments } : {}),
      },
    });
  };

  const answer = async (ask: OpenAsk, body: { index?: number; text?: string }) => {
    try {
      const res = await postJson("/api/chat/answer", {
        channel_id: channelId,
        ask_id: ask.ask_id,
        ...body,
      });
      const data = await readJson(res);
      if (!res.ok) {
        setNotice(`The answer was not taken. ${data.note || data.error || ""}`.trim());
        return false;
      }
      setNotice("");
      void poll();
      return true;
    } catch {
      setNotice("The answer was not taken. The dashboard did not answer.");
      return false;
    }
  };

  const busy = Boolean(agent?.busy) || liveCard?.status === "working";

  const send = async (interrupt?: boolean) => {
    const text = draft.trim();
    if (!channelId || sending || uploads.some((u) => !u.attachment)) return;
    if (!text && !uploads.length) return;
    if (answering) {
      if (answering.ask?.kind === "blocking" && text) {
        if (await answer(answering.ask, { text })) {
          setDraft("");
          setAnswering(null);
        }
        return;
      }
      const quoted = answering.question.split("\n").map((l) => `> ${l}`).join("\n");
      setAnswering(null);
      compose(`${quoted}\n${text}`, true);
      return;
    }
    if (busy && interrupt === undefined) {
      setBusyPrompt(true);
      return;
    }
    setBusyPrompt(false);
    compose(text, interrupt ?? true);
  };

  const retry = async (item: HistoryItem) => {
    const mine = outgoing.find((o) => o.item.messageId === item.messageId);
    if (mine) {
      void post({ ...mine, item: { ...mine.item, status: "sending", failReason: undefined } });
      return;
    }
    try {
      const res = await postJson("/api/chat/retry", {
        channel_id: channelId,
        message_id: item.messageId,
      });
      if (!res.ok) setNotice(`Could not send it again. ${(await readJson(res)).error || ""}`.trim());
      else void poll();
    } catch {
      setNotice("Could not send it again. The dashboard did not answer.");
    }
  };

  const stop = async (turnId: string) => {
    setStoppingTurn(turnId);
    try {
      const res = await postJson("/api/chat/turn-card/stop", { turn_id: turnId });
      if (!res.ok) setNotice(`Could not stop it. ${(await readJson(res)).error || ""}`.trim());
    } catch {
      setNotice("Could not stop it. The dashboard did not answer.");
    } finally {
      setStoppingTurn(null);
      void poll();
    }
  };

  const session = async (action: "reload" | "reset" | "pause" | "resume") => {
    const verb = action === "reset" ? "clear" : action;
    try {
      const res = await postJson(`/api/agents/${encodeURIComponent(agentName)}/${action}`);
      if (!res.ok) {
        setNotice(`Could not ${verb} ${name}. ${(await readJson(res)).error || ""}`.trim());
      } else {
        setNotice("");
      }
    } catch {
      setNotice(`Could not ${verb} ${name}. The dashboard did not answer.`);
    }
    void poll();
  };

  const closeSessionMenu = () => {
    setMenu(null);
    sessionBtn.current?.focus();
  };

  const addFiles = (files: File[]) => {
    const room = MAX_FILES - uploads.length;
    if (files.length > room) setNotice(`A message holds ${MAX_FILES} files at most.`);
    for (const file of files.slice(0, Math.max(0, room))) {
      const key = `${file.name}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      const preview =
        file.type.startsWith("image/") && typeof URL.createObjectURL === "function"
          ? URL.createObjectURL(file)
          : undefined;
      setUploads((prev) => [...prev, { key, name: file.name, preview }]);
      const form = new FormData();
      form.append("file", file);
      void (async () => {
        try {
          const res = await fetch("/api/chat/upload", { method: "POST", body: form });
          const data = await readJson(res);
          if (!res.ok || !data.local_path) throw new Error(String(data.error || ""));
          setUploads((prev) =>
            prev.map((u) => (u.key === key ? { ...u, attachment: data as ChatAttachment } : u))
          );
        } catch (error) {
          setUploads((prev) => prev.filter((u) => u.key !== key));
          setNotice(`Could not add ${file.name}. ${(error as Error).message}`.trim());
        }
      })();
    }
  };

  // ── State in words ─────────────────────────────────────────────────────

  const restarting = unreachable || Boolean(agent?.restarting);
  const outageSince = !channel?.direct ? overview?.discord_outage_since : null;
  const working = busy || pending.some((i) => i.processed === 1);
  const status = restarting
    ? overview
      ? `${name} is restarting`
      : "Restarting"
    : outageSince
      ? "Discord is out of reach"
      : agent?.paused
        ? `${name} is paused`
        : working
          ? `${name} is working`
          : agentName
            ? `${name} is here`
            : "";
  const activity = pending.map((i) => live[i.queueId!]?.activity).find(Boolean);

  const mentions = useMemo<MentionNames>(() => {
    const users: Record<string, string> = {};
    for (const m of history) if (m.authorId && m.authorId !== "0" && m.author) users[m.authorId] = m.author;
    return {
      users,
      channels: Object.fromEntries((overview?.channels ?? []).map((c) => [c.id, c.name])),
    };
  }, [history, overview]);

  const context: RowContext = {
    me: overview?.me ?? { name: "You", id: "0" },
    label,
    isRestarting: (who) =>
      unreachable || Boolean(overview?.agents.find((a) => a.name === who)?.restarting),
    mentions,
    outage: Boolean(outageSince),
    stoppingTurn,
    onStop: (turnId) => void stop(turnId),
    onAnswerCard: (who, question) => {
      const ask = history.find(
        (i) => i.ask?.kind === "blocking" && i.agent === who
      )?.ask;
      setAnswering({ question: ask?.question ?? question, ask });
      inputRef.current?.focus();
    },
    onQuickAnswer: (ask, index) => void answer(ask, { index }),
    onAnswerAsk: (ask) => {
      setAnswering({ question: ask.question, ask });
      inputRef.current?.focus();
    },
    onRetry: (item) => void retry(item),
  };

  const title = channel ? (channel.direct ? channel.name : `#${channel.name}`) : "";

  return (
    <div
      className="chat-view"
      data-testid="chat-view"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        addFiles(Array.from(e.dataTransfer?.files ?? []));
      }}
    >
      <header className="chat-top">
        <button
          ref={channelBtn}
          type="button"
          className="chat-chan-btn"
          aria-haspopup="menu"
          aria-expanded={menu === "channels"}
          onClick={() => setMenu(menu === "channels" ? null : "channels")}
        >
          {channel && !channel.direct && <span className="hash">#</span>}
          {channel?.name ?? "Chat"}
          <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 9l6 6 6-6" />
          </svg>
        </button>

        {menu === "channels" && overview && (
          <ChatMenu
            label="Channels"
            onClose={() => {
              setMenu(null);
              channelBtn.current?.focus();
            }}
          >
            {overview.channels.map((c) => (
              <button
                key={c.id}
                type="button"
                role="menuitem"
                className={c.id === channelId ? "on" : ""}
                onClick={() => choose(c.id)}
              >
                <b>{c.direct ? c.name : `#${c.name}`}</b>
                <small>
                  {c.description ||
                    (c.direct ? "Only here, not in Discord" : (c.default_agent ? `You and ${label(c.default_agent)}` : "Only to read"))}
                </small>
              </button>
            ))}
          </ChatMenu>
        )}

        <span className="chat-status">
          {agentName && <ConversationMetricsBadge agent={agentName} />}
          {status && <span className={`chat-dot ${restarting || outageSince || agent?.paused ? "off" : ""}`} />}
          <span data-testid="chat-state">{status}</span>
        </span>

        <button
          ref={sessionBtn}
          type="button"
          className="chat-ib"
          aria-label="Session: reload, clear, pause"
          aria-haspopup="menu"
          aria-expanded={menu === "session"}
          disabled={!agentName}
          onClick={() => setMenu(menu === "session" ? null : "session")}
        >
          <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M5 12v.01M12 12v.01M19 12v.01" strokeWidth="3.4" />
          </svg>
        </button>

        {menu === "session" && (
          <ChatMenu label="Session actions" className="right" onClose={closeSessionMenu}>
            <button type="button" role="menuitem" onClick={() => { closeSessionMenu(); void session("reload"); }}>
              <b>Reload</b>
            </button>
            <button type="button" role="menuitem" onClick={() => { closeSessionMenu(); setConfirmClear(true); }}>
              <b>Clear</b>
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                closeSessionMenu();
                void session(agent?.paused ? "resume" : "pause");
              }}
            >
              <b>{agent?.paused ? "Resume" : "Pause"}</b>
            </button>
          </ChatMenu>
        )}
      </header>

      {outageSince && (
        <div className="chat-banner" role="status">
          <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z" />
          </svg>
          <span>
            Discord is out of reach since{" "}
            {new Date(outageSince * 1000)
              .toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })
              .toLowerCase()}
            . You can go on here. {name} answers, and Discord gets these messages when it is back.
          </span>
        </div>
      )}

      {channel?.missing_manage_webhooks && (
        <p className="chat-perm-line" role="note">
          {overview?.webhook_missing_perm_message}
        </p>
      )}

      <div ref={logRef} className={`chat-log${hasOverflow ? " has-overflow" : ""}`} onScroll={onScroll}>
        {loaded.channel === channelId && loaded.hasMore && (
          <button type="button" className="chat-btn bare chat-older" disabled={loadingOlder} onClick={() => void loadOlder()}>
            {loadingOlder ? "Loading older messages…" : "Load older messages"}
          </button>
        )}
        {loaded.channel === channelId && channelId && !items.length && (
          <p className="chat-empty">
            {channel?.direct ? `Say something to ${name}.` : `This is the start of ${title}.`}
          </p>
        )}
        {!overview && unreachable && (
          <p className="chat-empty" role="status">
            The agent server does not answer. This page tries again by itself.
          </p>
        )}
        <ChatRows items={items} ctx={context} />
        {pending.some((i) => i.processed === 1) && liveCard?.status !== "working" && (
          <p className="chat-typing">
            {name} is working…{activity ? ` ${activity}` : ""}
          </p>
        )}
      </div>

      {!atBottom && (
        <button type="button" className="chat-btn chat-jump" onClick={jumpToLatest}>
          Jump to latest
        </button>
      )}

      {notice && (
        <p className="chat-notice" role="alert">
          <span>{notice}</span>
          <button type="button" className="chat-ib" aria-label="Dismiss" onClick={() => setNotice("")}>
            ×
          </button>
        </p>
      )}

      {busyPrompt && (
        <div className="chat-ask-first" role="dialog" aria-label={`${name} is working`}>
          <p>{name} is working. Interrupt now, or queue the message for afterwards?</p>
          <div className="chat-card-acts">
            <button type="button" className="chat-btn main" onClick={() => void send(true)}>
              Interrupt
            </button>
            <button type="button" className="chat-btn" onClick={() => void send(false)}>
              Queue it
            </button>
            <button type="button" className="chat-btn bare" onClick={() => setBusyPrompt(false)}>
              Cancel
            </button>
          </div>
        </div>
      )}

      {confirmClear && (
        <div className="chat-ask-first" role="alertdialog" aria-label={`Clear ${name}'s session`}>
          <p>
            Clear {name}&apos;s session? {name} forgets the conversation it is holding now, and that
            cannot be undone. The messages on this page and saved memory stay.
          </p>
          <div className="chat-card-acts">
            <button
              type="button"
              className="chat-btn main"
              onClick={() => {
                setConfirmClear(false);
                void session("reset");
              }}
            >
              Clear session
            </button>
            <button type="button" className="chat-btn" autoFocus onClick={() => setConfirmClear(false)}>
              Keep it
            </button>
          </div>
        </div>
      )}

      {channel && !agentName ? (
        <p className="chat-empty">No agent answers in {title}, so you can only read it here.</p>
      ) : (
      <ChatComposer
        label={channel?.direct ? `Message ${name}` : `Message ${title}`.trim()}
        draft={draft}
        onDraft={setDraft}
        uploads={uploads}
        onFiles={addFiles}
        onRemoveFile={(key) => setUploads((prev) => prev.filter((u) => u.key !== key))}
        quote={answering?.question ?? null}
        onDropQuote={() => setAnswering(null)}
        onSend={() => void send()}
        sending={sending}
        inputRef={inputRef}
      />
      )}
    </div>
  );
}
