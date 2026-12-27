"use client";

/** The message box: text, files (picked, pasted or dropped) and the quoted question. */

import React, { useEffect, useRef } from "react";
import type { ChatAttachment } from "@/lib/chatMessage";

export interface Upload {
  key: string;
  name: string;
  preview?: string;
  attachment?: ChatAttachment;
}

const MAX_ROWS = 8;

export function ChatComposer({
  label,
  draft,
  onDraft,
  uploads,
  onFiles,
  onRemoveFile,
  quote,
  onDropQuote,
  onSend,
  sending,
  inputRef,
}: {
  label: string;
  draft: string;
  onDraft: (text: string) => void;
  uploads: Upload[];
  onFiles: (files: File[]) => void;
  onRemoveFile: (key: string) => void;
  /** The question being answered. */
  quote: string | null;
  onDropQuote: () => void;
  onSend: () => void;
  sending: boolean;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
}) {
  const picker = useRef<HTMLInputElement | null>(null);
  const uploading = uploads.some((u) => !u.attachment);
  const empty = !draft.trim() && !uploads.length;

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    const line = parseFloat(getComputedStyle(el).lineHeight) || 24;
    if (el.scrollHeight) el.style.height = `${Math.min(el.scrollHeight, line * MAX_ROWS + 20)}px`;
  }, [draft, inputRef]);

  return (
    <form
      className="chat-box"
      onSubmit={(e) => {
        e.preventDefault();
        onSend();
      }}
    >
      {quote !== null && (
        <div className="chat-quoting">
          <blockquote>{quote}</blockquote>
          <button type="button" className="chat-ib" aria-label="Stop answering this question" onClick={onDropQuote}>
            ×
          </button>
        </div>
      )}
      {uploads.length > 0 && (
        <ul className="chat-files" aria-label="Files to send">
          {uploads.map((u) => (
            <li key={u.key}>
              {u.preview && <img src={u.preview} alt="" />}
              <span>{u.attachment ? u.name : `Uploading ${u.name}…`}</span>
              <button type="button" className="chat-ib" aria-label={`Remove ${u.name}`} onClick={() => onRemoveFile(u.key)}>
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="chat-compose">
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          onChange={(e) => {
            onFiles(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
        <button type="button" className="chat-ib" aria-label="Add a file" onClick={() => picker.current?.click()}>
          <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 5v14M5 12h14" />
          </svg>
        </button>
        <textarea
          ref={inputRef}
          rows={1}
          value={draft}
          onChange={(e) => onDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              onSend();
            }
          }}
          onPaste={(e) => {
            const files = Array.from(e.clipboardData?.files ?? []);
            if (files.length) {
              e.preventDefault();
              onFiles(files);
            }
          }}
          placeholder={label}
          aria-label={label}
        />
        <button type="submit" className="chat-send" aria-label="Send" disabled={sending || uploading || empty}>
          <svg className="chat-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 19V6M6 11l6-6 6 6" />
          </svg>
        </button>
      </div>
    </form>
  );
}
