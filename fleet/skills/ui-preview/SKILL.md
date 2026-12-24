---
name: ui-preview
description: "Serve a local HTML file, folder or repo at a URL for Playwright. Use to preview or screenshot a local UI."
---

# ui-preview — looking at a UI, without reinventing it

Between 07-22 and 08-05, six sessions hand-rolled 42 local server launches to
look at a UI. Every one improvised the same procedure, and each rediscovered
the same traps in the same order. Nothing was ever written down, so the next
session started from `sleep 2` again.

```bash
$HOME/.karakos/workspace/skills/ui-preview/scripts/ui-preview.sh serve <path>     # prints a URL on stdout
$HOME/.karakos/workspace/skills/ui-preview/scripts/ui-preview.sh stop <port>
$HOME/.karakos/workspace/skills/ui-preview/scripts/ui-preview.sh stop --all
$HOME/.karakos/workspace/skills/ui-preview/scripts/ui-preview.sh list
$HOME/.karakos/workspace/skills/ui-preview/scripts/ui-preview.sh selftest
```

`<path>` is an `.html` file, a directory of static files, or a repo with a
`package.json` (served with vite). **stdout is the URL and nothing else** —
every message goes to stderr, so `url=$(... serve x.html)` is safe.

Then navigate Playwright at the URL it printed. Stop it when you are done.

## The four traps, and why they are handled rather than documented

**1. Playwright refuses `file://`.** Four sessions learned this the hard way,
one dead tool call each (07-25, 07-29, 08-04, 08-05), then each invented the
same `python3 -m http.server` workaround independently — on two different ports
for the same task on consecutive nights. `serve` never hands back a `file:` URL.

**2. A fixed `sleep` is a guess.** `npx vite --port 5199` was hand-launched 32
times across two sessions. One launch had no readiness check and a navigate ten
minutes later returned `net::ERR_CONNECTION_REFUSED`; the correct
`$HOME/.karakos/workspace/bin/wait-for.sh` guard was derived *ten seconds after* that failure, used for
the rest of that session, and then lost with the transcript. It is now the only
path: `serve` gates on `curl` succeeding and fails loudly on timeout rather than
handing back a URL that will refuse the connection.

**3. Bare `pkill -f` is blocked, correctly.** Teardown was attempted twice as
`pkill -f "vite --port 5199"`, which the Karakos rail refuses — `pkill -f`
matches the calling shell's own command line and has killed a session
mid-command. `stop` goes through `$HOME/.karakos/workspace/bin/safe-pkill.sh` with a port-scoped pattern.

**4. Servers leak.** One `http.server` held its port for fifty minutes before
anyone remembered it. `list` shows what is up, `stop --all` clears everything,
and ports come from a fixed table (`static` 8801, `repo` 5199) rather than being
picked out of the air, so two sessions cannot silently collide.

## The trap the skill itself hit

`serve` launches with `setsid --fork` and all three descriptors closed. Plain
backgrounding is not enough, and plain `setsid` is not either — it execs in
place when already a process-group leader and keeps the caller's stdout, so
`url=$(ui-preview serve ...)` hangs forever on a pipe the server is still
holding. Every hand-rolled launch in the friction log ran bare and never
captured its output, which is the only reason nobody hit this before.

## The browser half

`ui-preview` serves. It says nothing about the browser holding the other end,
and that is where the last four preview sessions actually broke.

**Trap 4 — the shared Chromium profile.** The Playwright MCP browser uses one
profile path. A second session against it fails with:

```
Browser is already in use for .../mcp-chromium-<hash>, use --isolated
```

Four collisions across 12 days and three sessions (07-28, 08-03, and twice on
08-09 thirteen minutes apart). The error names its own fix and it still
recurred, because the obvious recovery — killing the holder — is blocked by the
`pkill -f` rail, so the loop has no exit. **Launch isolated, or drive Playwright
directly from a script in the repo rather than through the shared MCP browser.**
The second is usually easier and is what unblocked 08-09:

```js
import { chromium } from '@playwright/test';
const b = await chromium.launch();
const page = await (await b.newContext({ viewport: {...} })).newPage();
```

Run it from the repo that has `@playwright/test` installed, or node cannot
resolve the import — a scratch file in `/tmp` will not work.

**Trap 5 — `hasTouch` is not implied by a phone viewport.** Setting a 844x390
viewport gets you a phone-sized desktop browser. `locator.tap()` then throws:

```
locator.tap: The page does not support tap. Use hasTouch context option
```

Tap is the entire point of a mobile check, so a mobile context without
`hasTouch: true` is testing the wrong thing even when it does not throw:

```js
await browser.newContext({ viewport: { width: 844, height: 390 }, hasTouch: true })
```

**Trap 6 — `locator.click()` can hang where the app is fine.** On a page with
continuously-animating fixed layers, Playwright's actionability check can sit
at "scrolling into view if needed" forever on an element that is visible and
clickable. `page.evaluate(el => el.click())` succeeding where `locator.click()`
times out is the tell that the harness, not the app, is stuck. Do not paper
over it with `{ force: true }` — that converts an unexplained harness problem
into a permanently untrustworthy test. Prefer removing the animation from the
test path (seed the setting off) or running against a production build.

## Per-repo notes

**Apps with a title screen:** click its start button before screenshotting or every
screenshot is of the splash.

Add a line here when you learn something a screenshot depends on. That is the
whole point of the file.

## Verifying

`selftest` serves a file whose name contains a space, asserts the URL is
percent-encoded, fetches it, stops it, and asserts the port is free afterwards.
A gate that cannot fail is not a gate.

```
── ui-preview --selftest ──
  ok    spaces in the filename are URL-encoded
  ok    the served URL actually returns the file
  ok    stop actually frees the port
PASS  ui-preview serves, encodes, and tears down
```
