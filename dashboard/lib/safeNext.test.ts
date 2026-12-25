import { describe, expect, it } from "vitest";
import { safeNext } from "./safeNext";

describe("safeNext", () => {
  it("keeps the secrets page and a valid name", () => {
    expect(safeNext("/settings/secrets")).toBe("/settings/secrets");
    expect(safeNext("/settings/secrets?name=gog-keyring-password")).toBe(
      "/settings/secrets?name=gog-keyring-password",
    );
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
