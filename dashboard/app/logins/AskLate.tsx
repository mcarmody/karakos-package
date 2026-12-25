"use client";

import Link from "next/link";
import { lateCopy, type AskLanding } from "./lib/logins";
import { BUTTON } from "./fieldStyles";

/**
 * What a link to /logins/save/<askId> says when nothing needs saving: someone else
 * saved it, nothing is waiting, or it is another account's private login. Never an error page.
 */
export default function AskLate({ landing }: { landing: Exclude<AskLanding, { state: "pending" }> }) {
  const copy = lateCopy(landing);
  const href =
    copy.button === "open"
      ? landing.state === "resolved" && landing.login_id
        ? `/logins/${landing.login_id}`
        : "/logins"
      : "/logins/new";
  const label = copy.button === "open" ? "Open the login" : "Save it anyway";
  return (
    <section
      aria-label="About this link"
      data-testid="ask-late"
      data-state={landing.state}
      style={{ display: "grid", gap: 6, padding: "14px 16px", borderRadius: 14, border: "1px solid var(--line)", background: "var(--surface)" }}
    >
      <h2 style={{ margin: 0, fontSize: "1.05em", fontWeight: 600, color: "var(--ink)" }}>{copy.title}</h2>
      {copy.line && <p style={{ margin: 0 }}>{copy.line}</p>}
      {copy.button && (
        <div style={{ paddingTop: 4 }}>
          <Link href={href} style={{ ...BUTTON, display: "inline-flex", alignItems: "center", textDecoration: "none" }}>
            {label}
          </Link>
        </div>
      )}
    </section>
  );
}
