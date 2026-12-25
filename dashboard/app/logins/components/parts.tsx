"use client";

// The grouped-list parts the login screens draw with.

import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";

const sectionLabel: CSSProperties = {
  fontSize: 12,
  fontWeight: 600,
  textTransform: "uppercase",
  letterSpacing: "0.06em",
  color: "var(--ink-2)",
  margin: "20px 2px 8px",
};

export function SectionLabel({ children }: { children: ReactNode }) {
  return <div style={sectionLabel}>{children}</div>;
}

export function Group({ children }: { children: ReactNode }) {
  return (
    <div style={{ background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 16, overflow: "hidden" }}>{children}</div>
  );
}

const chevron = (
  <svg aria-hidden="true" width={18} height={18} viewBox="0 0 24 24" fill="none" stroke="var(--ink-3)" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" style={{ flex: "none" }}>
    <path d="m9 18 6-6-6-6" />
  </svg>
);

export interface RowProps {
  title: string;
  /** Set for a link row. */
  href?: string;
  /** Set for a button row. */
  onTap?: () => void;
  /** The words at the right. Omitted for a row that has none. */
  value?: ReactNode;
  /** The first row of a group has no rule above it. */
  first?: boolean;
  /** A second line under the title, in 13 px muted type. Omitted for a one-line row. */
  sub?: ReactNode;
  /** A mark after the title. */
  titleAfter?: ReactNode;
  /** The accessible name, when the visible words are not the whole of it. */
  ariaLabel?: string;
  /** The row is the open one: marked aria-current and drawn on the raised ground. */
  current?: boolean;
}

const rowBase: CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 12,
  minHeight: 52,
  padding: "8px 14px",
  width: "100%",
  boxSizing: "border-box",
  background: "transparent",
  border: 0,
  color: "var(--ink)",
  font: "inherit",
  textAlign: "left",
  textDecoration: "none",
};

export const pageH1: CSSProperties = { fontFamily: "var(--font-home-serif)", fontSize: 34, fontWeight: 600, margin: "8px 0 0", color: "var(--ink)" };

/** One row of a group: a title, optional value and a chevron. A link or a button. */
export function Row({ title, href, onTap, value, first, sub, titleAfter, ariaLabel, current }: RowProps) {
  const style: CSSProperties = { ...rowBase, borderTop: first ? 0 : "1px solid var(--line)", ...(current ? { background: "var(--surface-2)" } : {}) };
  const titleText = (
    <span style={{ fontSize: 16, color: "var(--ink)", whiteSpace: "nowrap", flex: "1 1 auto" }}>{title}</span>
  );
  const body = (
    <>
      {sub === undefined ? (
        titleText
      ) : (
        <span style={{ display: "grid", gap: 2, flex: "1 1 auto", minWidth: 0 }}>
          <span style={{ fontSize: 16, color: "var(--ink)", overflowWrap: "anywhere" }}>
            {title}
            {titleAfter != null && <span style={{ marginLeft: 8, verticalAlign: "middle" }}>{titleAfter}</span>}
          </span>
          <span style={{ fontSize: 13, color: "var(--ink-2)", overflowWrap: "anywhere" }}>{sub}</span>
        </span>
      )}
      {value !== undefined && value !== null && value !== "" && (
        <span style={{ fontSize: 14, color: "var(--ink-2)", maxWidth: "46%", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{value}</span>
      )}
      {chevron}
    </>
  );
  if (href) {
    return (
      <Link href={href} style={style} aria-label={ariaLabel} aria-current={current ? "true" : undefined}>
        {body}
      </Link>
    );
  }
  return (
    <button type="button" onClick={onTap} style={style} aria-label={ariaLabel} aria-current={current ? "true" : undefined}>
      {body}
    </button>
  );
}
