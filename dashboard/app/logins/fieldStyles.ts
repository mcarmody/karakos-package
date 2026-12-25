import type { CSSProperties } from "react";

/** Shared look for the login screens' fields and buttons. Tokens only; fields sit at 16 px or more, so a phone does not zoom on focus. */
export const FIELD_LABEL: CSSProperties = { display: "grid", gap: 6, fontSize: "0.9em", color: "var(--ink-2)" };

export const FIELD: CSSProperties = {
  width: "100%",
  boxSizing: "border-box",
  minHeight: 44,
  padding: "0 12px",
  border: "1px solid var(--line)",
  borderRadius: 12,
  background: "var(--surface)",
  color: "var(--ink)",
  font: "inherit",
  fontSize: "max(16px, 1em)",
};

export const BUTTON: CSSProperties = {
  minHeight: 44,
  minWidth: 44,
  padding: "0 16px",
  borderRadius: 999,
  border: "1px solid var(--line)",
  background: "var(--surface)",
  color: "var(--ink)",
  font: "inherit",
  fontWeight: 600,
  cursor: "pointer",
};

export const PRIMARY: CSSProperties = { ...BUTTON, background: "var(--accent)", borderColor: "var(--accent)", color: "var(--on-accent)" };

export const DANGER: CSSProperties = { ...BUTTON, background: "var(--bad-text)", borderColor: "var(--bad-text)", color: "var(--surface)" };

export const DISABLED: CSSProperties = { opacity: 0.55, cursor: "not-allowed" };

export const NOTE: CSSProperties = { margin: 0, fontSize: "0.85em", color: "var(--ink-2)" };

export const ERROR: CSSProperties = { margin: 0, fontSize: "0.9em", color: "var(--bad-text)" };
