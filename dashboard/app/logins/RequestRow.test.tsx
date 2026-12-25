import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import RequestRow from "./RequestRow";
import type { LoginRequest } from "./lib/logins";

// A request row names its kind, shows the Both chip when it is for both, and never carries a sign-in page or account.
const REQ: LoginRequest = {
  id: "ask-000001",
  kind: "rejected",
  site_name: "Example Shop",
  errand_title: "Reordering paper towels",
  created_at: 1_796_700_000,
  for: "both",
  login_id: "login-shop",
};

describe("RequestRow", () => {
  it("renders the title, the Both chip and the errand, and links to the login's page", () => {
    const html = renderToStaticMarkup(<RequestRow request={REQ} now={new Date("2026-12-08T20:00:00Z")} first={true} bothLabel="Both" />);
    expect(html).toContain("Example Shop rejected the password");
    expect(html).toContain("Both");
    expect(html).toContain("Reordering paper towels");
    expect(html).toContain('href="/logins/login-shop"');
    expect(html).not.toContain("sign_in_url");
    expect(html).not.toContain("example.invalid");
  });

  it("has no Both chip for a private request", () => {
    const html = renderToStaticMarkup(<RequestRow request={{ ...REQ, for: "me" }} now={new Date()} first={false} bothLabel="Both" />);
    expect(html).not.toContain(">Both<");
  });
});
