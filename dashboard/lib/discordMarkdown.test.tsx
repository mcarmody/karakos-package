// @vitest-environment jsdom
import React from "react";
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { DiscordMarkdown } from "./discordMarkdown";

describe("DiscordMarkdown — hostile inputs render as text", () => {
  const hostile = [
    `<script>alert('xss')</script>`,
    `<img src=x onerror="alert(1)">`,
    `<iframe src="https://evil.example.com"></iframe>`,
    `<svg onload=alert(1)></svg>`,
    `[click me](javascript:alert(1))`,
    `[data link](data:text/html,<script>alert(1)</script>)`,
    `**<script>alert(2)</script>**`,
  ];

  for (const payload of hostile) {
    it(`renders safely as text: ${payload}`, () => {
      const html = renderToStaticMarkup(<DiscordMarkdown content={payload} />);
      const div = document.createElement("div");
      div.innerHTML = html;
      expect(div.querySelector("script")).toBeNull();
      expect(div.querySelector("iframe")).toBeNull();
      expect(div.querySelector("img")).toBeNull();
      expect(div.querySelector("svg")).toBeNull();
      const link = div.querySelector("a");
      if (link) {
        expect(link.getAttribute("href")).toMatch(/^https?:\/\//);
        expect(link.getAttribute("rel")).toBe("noopener noreferrer");
      }
      expect(div.textContent).toContain(payload.replace(/\*\*/g, ""));
    });
  }

  it("renders mentions as names and safe https links", () => {
    const html = renderToStaticMarkup(
      <DiscordMarkdown
        content="Hi <@12345> in <#67890>, see https://example.com"
        mentions={{ users: { "12345": "Maya" }, channels: { "67890": "general" } }}
      />
    );
    const div = document.createElement("div");
    div.innerHTML = html;
    expect(div.textContent).toContain("@Maya");
    expect(div.textContent).toContain("#general");
    const a = div.querySelector("a");
    expect(a?.getAttribute("href")).toBe("https://example.com/");
  });
});
