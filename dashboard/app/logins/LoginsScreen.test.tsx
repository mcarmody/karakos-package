import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import LoginsScreen from "./LoginsScreen";
import BackLink from "./components/BackLink";

// The Logins page reads Settings back, and its Add is the soft pill. The list itself loads in the
// browser, so this renders the first paint only.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }), usePathname: () => "/logins" }));

describe("LoginsScreen", () => {
  it("first paint: back link reads Settings, the heading is Logins, and Today is not the back link", () => {
    const html = renderToStaticMarkup(<LoginsScreen />);
    expect(html).toContain("<h1");
    expect(html).toContain("Logins");
    expect(html).toContain('href="/settings"');
    expect(html).toContain("Settings");
    expect(html).not.toContain('href="/"');
    expect(html).toContain("Loading logins");
  });

  it("the heading is the Settings h1 style, and the Add button reads + Add", () => {
    const html = renderToStaticMarkup(<LoginsScreen />);
    expect(html).toContain("font-size:34px;font-weight:600");
    expect(html).toContain("+ Add");
    expect(html).not.toContain(">Add<");
  });

  it("the back link is the shared BackLink, pointing at Settings", () => {
    const html = renderToStaticMarkup(<BackLink href="/settings" label="Settings" />);
    expect(html).toContain('href="/settings"');
    expect(html).toContain(">Settings<");
  });
});
