"use client";

import type { CSSProperties } from "react";
import { monogram, ownerColour, siteName, toneColor, type Login, type Tone } from "./lib/logins";

export interface LoginRowProps {
  login: Login;
  /** The last-use line, already worded by the parent (useLine or needsLine). */
  line: string;
  tone: Tone;
  /** The owner's name or "Both", when the same site appears twice. */
  tag: string | null;
  /** The accounts that can own a login: they set the colour of the bar. */
  accounts: string[];
  selected: boolean;
  onOpen: () => void;
}

/** One login in the list. The whole row is one button; its name says the site, the account and the last use. */
export default function LoginRow({ login, line, tone, tag, accounts, selected, onOpen }: LoginRowProps) {
  const name = siteName(login);
  const bar: CSSProperties = {
    position: "absolute", left: 0, top: 0, bottom: 0, width: 3, background: ownerColour(login.owner, accounts),
  };
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-current={selected ? "true" : undefined}
      aria-label={`${name}, ${login.username}, ${line}`}
      style={{
        position: "relative",
        display: "grid",
        gridTemplateColumns: "40px minmax(0, 1fr)",
        gap: 12,
        alignItems: "center",
        width: "100%",
        boxSizing: "border-box",
        minHeight: 56,
        padding: "10px 12px 10px 16px",
        border: 0,
        borderBottom: "1px solid var(--line)",
        background: selected ? "var(--surface-2)" : "transparent",
        color: "var(--ink)",
        font: "inherit",
        textAlign: "left",
        cursor: "pointer",
      }}
    >
      <span aria-hidden="true" style={bar} />
      <span
        aria-hidden="true"
        style={{
          width: 40, height: 40, borderRadius: 10, display: "inline-flex", alignItems: "center", justifyContent: "center",
          background: "var(--surface-2)", color: "var(--ink)", fontWeight: 600, fontSize: "0.9em",
        }}
      >
        {monogram(name)}
      </span>
      <span style={{ minWidth: 0, display: "grid", gap: 2 }}>
        <span style={{ fontWeight: 600, overflowWrap: "anywhere" }}>
          {name}
          {tag && <span style={{ marginLeft: 8, fontSize: "0.75em", fontWeight: 500, color: "var(--ink-2)" }}>{tag}</span>}
        </span>
        <span style={{ fontSize: "0.85em", color: "var(--ink-2)", overflowWrap: "anywhere" }}>{login.username}</span>
        <span style={{ fontSize: "0.85em", color: toneColor(tone), overflowWrap: "anywhere" }}>{line}</span>
      </span>
    </button>
  );
}

