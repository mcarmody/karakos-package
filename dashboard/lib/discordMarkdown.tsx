"use client";

import React, { type ReactNode } from "react";

export interface MentionNames {
  users?: Record<string, string>;
  roles?: Record<string, string>;
  channels?: Record<string, string>;
}

const SAFE_URL_RE = /^https?:\/\/[^\s<>]+$/i;

// Ordered token matcher for Discord inline formatting. Text is ALWAYS emitted
// as React text nodes — never HTML strings, never dangerouslySetInnerHTML.
const INLINE_PATTERN =
  "(`[^`\\n]+`)|(\\*\\*[^*\\n]+?\\*\\*)|(__[^_\\n]+?__)|(~~[^~\\n]+?~~)|(\\|\\|[^|\\n]+?\\|\\|)|(\\*[^*\\n]+?\\*)|(<@!?([0-9]+)>)|(<@&([0-9]+)>)|(<#([0-9]+)>)|(\\[([^\\]]+)\\]\\(([^)\\s]+)\\))|(https?:\\/\\/[^\\s<>\"')]+)";

function safeHref(raw: string): string | null {
  if (!SAFE_URL_RE.test(raw)) return null;
  try {
    const u = new URL(raw);
    if (u.protocol === "http:" || u.protocol === "https:") return u.href;
  } catch {
    return null;
  }
  return null;
}

export function renderInlineDiscord(
  text: string,
  mentions: MentionNames = {},
  keyPrefix = "i"
): ReactNode[] {
  const out: ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let idx = 0;

  const inlineRe = new RegExp(INLINE_PATTERN, "g");
  while ((match = inlineRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      out.push(text.slice(lastIndex, match.index));
    }
    const key = `${keyPrefix}-${idx++}`;

    if (match[1]) {
      // `inline code`
      out.push(<code key={key}>{match[1].slice(1, -1)}</code>);
    } else if (match[2]) {
      // **bold**
      out.push(
        <strong key={key}>
          {renderInlineDiscord(match[2].slice(2, -2), mentions, `${key}-b`)}
        </strong>
      );
    } else if (match[3]) {
      // __underline__
      out.push(
        <u key={key}>
          {renderInlineDiscord(match[3].slice(2, -2), mentions, `${key}-u`)}
        </u>
      );
    } else if (match[4]) {
      // ~~strike~~
      out.push(
        <s key={key}>
          {renderInlineDiscord(match[4].slice(2, -2), mentions, `${key}-s`)}
        </s>
      );
    } else if (match[5]) {
      // ||spoiler||
      out.push(
        <span key={key} className="chat-spoiler" title="Spoiler">
          {match[5].slice(2, -2)}
        </span>
      );
    } else if (match[6]) {
      // *italic*
      out.push(
        <em key={key}>
          {renderInlineDiscord(match[6].slice(1, -1), mentions, `${key}-e`)}
        </em>
      );
    } else if (match[7]) {
      // <@userId>
      const id = match[8];
      const name = mentions.users?.[id] || `user-${id.slice(-4)}`;
      out.push(
        <span key={key} className="chat-mention">
          @{name}
        </span>
      );
    } else if (match[9]) {
      // <@&roleId>
      const id = match[10];
      const name = mentions.roles?.[id] || `role-${id.slice(-4)}`;
      out.push(
        <span key={key} className="chat-mention">
          @{name}
        </span>
      );
    } else if (match[11]) {
      // <#channelId>
      const id = match[12];
      const name = mentions.channels?.[id] || `channel-${id.slice(-4)}`;
      out.push(
        <span key={key} className="chat-mention">
          #{name}
        </span>
      );
    } else if (match[13]) {
      // [label](url) — allow only http:/https:
      const label = match[14];
      const href = safeHref(match[15]);
      if (href) {
        out.push(
          <a key={key} href={href} target="_blank" rel="noopener noreferrer">
            {label}
          </a>
        );
      } else {
        out.push(match[13]);
      }
    } else if (match[16]) {
      // Bare http(s) URL
      const href = safeHref(match[16]);
      if (href) {
        out.push(
          <a key={key} href={href} target="_blank" rel="noopener noreferrer">
            {match[16]}
          </a>
        );
      } else {
        out.push(match[16]);
      }
    }

    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < text.length) {
    out.push(text.slice(lastIndex));
  }
  return out;
}

export function DiscordMarkdown({
  content,
  mentions,
}: {
  content: string;
  mentions?: MentionNames;
}) {
  if (!content) return null;

  // Split out fenced code blocks (```lang\n...\n```) first.
  const segments = content.split(/(```[\s\S]*?```)/g);
  const blocks: ReactNode[] = [];

  segments.forEach((seg, sIdx) => {
    if (!seg) return;
    if (seg.startsWith("```") && seg.endsWith("```") && seg.length >= 6) {
      const inner = seg.slice(3, -3);
      const nl = inner.indexOf("\n");
      const code = nl >= 0 ? inner.slice(nl + 1) : inner;
      blocks.push(
        <pre key={`pre-${sIdx}`} className="chat-codeblock">
          <code>{code.replace(/\n$/, "")}</code>
        </pre>
      );
      return;
    }

    const lines = seg.split("\n");
    let listItems: string[] = [];
    let quoteLines: string[] = [];

    const flushList = (keySuffix: string) => {
      if (!listItems.length) return;
      blocks.push(
        <ul key={`ul-${sIdx}-${keySuffix}`}>
          {listItems.map((li, i) => (
            <li key={i}>{renderInlineDiscord(li, mentions, `li-${sIdx}-${keySuffix}-${i}`)}</li>
          ))}
        </ul>
      );
      listItems = [];
    };

    const flushQuote = (keySuffix: string) => {
      if (!quoteLines.length) return;
      blocks.push(
        <blockquote key={`q-${sIdx}-${keySuffix}`} className="chat-quote">
          {quoteLines.map((ql, i) => (
            <p key={i}>{renderInlineDiscord(ql, mentions, `q-${sIdx}-${keySuffix}-${i}`)}</p>
          ))}
        </blockquote>
      );
      quoteLines = [];
    };

    lines.forEach((line, lIdx) => {
      const liMatch = /^\s*[-*]\s+(.+)$/.exec(line);
      const qMatch = /^>\s?(.*)$/.exec(line);
      if (liMatch) {
        flushQuote(`l${lIdx}`);
        listItems.push(liMatch[1]);
      } else if (qMatch) {
        flushList(`q${lIdx}`);
        quoteLines.push(qMatch[1]);
      } else {
        flushList(`p${lIdx}`);
        flushQuote(`p${lIdx}`);
        if (line.trim() !== "") {
          blocks.push(
            <p key={`p-${sIdx}-${lIdx}`}>
              {renderInlineDiscord(line, mentions, `p-${sIdx}-${lIdx}`)}
            </p>
          );
        }
      }
    });

    flushList("end");
    flushQuote("end");
  });

  return <>{blocks}</>;
}
