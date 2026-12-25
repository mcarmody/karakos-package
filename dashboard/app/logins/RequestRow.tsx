"use client";

// One login request on the Logins page. Tapping it opens the request's first step; it signs nothing.

import type { CSSProperties } from "react";
import { Row } from "./components/parts";
import { requestRowView, type LoginRequest } from "./lib/logins";

export interface RequestRowProps {
  request: LoginRequest;
  now: Date;
  first: boolean;
  /** The word on the chip of a request for every account. */
  bothLabel: string;
}

const BOTH: CSSProperties = {
  display: "inline-block",
  padding: "0 8px",
  borderRadius: 999,
  border: "1px solid var(--line)",
  fontSize: 12,
  fontWeight: 600,
  lineHeight: "20px",
  color: "var(--ink-2)",
  verticalAlign: "middle",
};

export default function RequestRow({ request, now, first, bothLabel }: RequestRowProps) {
  const v = requestRowView(request, now);
  return (
    <Row
      title={v.title}
      sub={v.sub}
      href={v.href}
      first={first}
      titleAfter={v.both ? <span style={BOTH}>{bothLabel}</span> : null}
    />
  );
}
