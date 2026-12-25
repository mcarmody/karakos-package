import Link from "next/link";
import type { CSSProperties } from "react";

export interface BackLinkProps {
  href: string;
  /** The label after the caret, for example "Meals" or "Today". */
  label: string;
}

const style: CSSProperties = {
  justifySelf: "start",
  display: "inline-flex",
  alignItems: "center",
  gap: 4,
  minHeight: 44,
  padding: "0 4px 0 0",
  color: "var(--accent)",
  fontWeight: 600,
  textDecoration: "none",
};

/** The one way back from a page one level below a tab: a left caret, then the label. */
export default function BackLink({ href, label }: BackLinkProps) {
  return (
    <Link href={href} style={style}>
      <svg aria-hidden="true" width={20} height={20} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" style={{ flex: "none" }}>
        <path d="M15 6l-6 6 6 6" />
      </svg>
      <span>{label}</span>
    </Link>
  );
}
