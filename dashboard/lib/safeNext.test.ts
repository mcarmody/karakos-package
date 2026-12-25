import { describe, expect, it } from "vitest";
import { safeNext } from "./safeNext";

describe("safeNext", () => {
  it("keeps the secrets page and a valid name", () => {
    expect(safeNext("/settings/secrets")).toBe("/settings/secrets");
    expect(safeNext("/settings/secrets?name=gog-keyring-password")).toBe(
      "/settings/secrets?name=gog-keyring-password",
    );
  });

  it("keeps the links a login ask carries", () => {
    const id = "0".repeat(24);
    for (const v of ["/logins", "/logins/save/ask-0a1b2c3d4e", `/logins/${id}`, `/logins/${id}?ask=ask-0a1b2c3d4e`]) {
      expect(safeNext(v)).toBe(v);
    }
    for (const v of ["/logins/", "/logins/new?url=x", "/logins/save/../x", `/logins/${id}?ask=x`, "//evil.test/logins"]) {
      expect(safeNext(v)).toBeNull();
    }
  });

  it("refuses everything else", () => {
    for (const v of [
      null,
      "",
      "/",
      "/settings",
      "//evil.test/settings/secrets",
      "https://evil.test/settings/secrets",
      "/settings/secrets?name=Bad",
      "/settings/secrets?name=abc&value=x",
      "/settings/secrets?value=x",
      "/settings/secrets/../costs",
      "/settings/secrets\n",
    ]) {
      expect(safeNext(v)).toBeNull();
    }
  });
});
