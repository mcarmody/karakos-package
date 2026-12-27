#!/usr/bin/env python3
"""Walks the whole setup in a real browser against the mock server, or with
--server real against the product's own server (see real-server.py).

    python3 wizard/dev/walk.py OUT_DIR [--server real] [--dark] [--width 1280 --height 800]

Fills every kind of field, takes each refusal once, installs, and saves one
picture per screen. Every screen is measured: text contrast (APCA), clipped
text, target size and sideways scrolling. Exits 1 on any finding, console
error or blocked resource. Needs Playwright and its Chromium.
"""
import argparse, subprocess, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
AUDIT = r"""() => {
  const lin = c => Math.pow(c / 255, 2.4), Y = ([r, g, b]) => { const y = .2126729 * lin(r) + .7151522 * lin(g) + .072175 * lin(b); return y > .022 ? y : y + Math.pow(.022 - y, 1.414); };
  const lc = (t, b) => { const yt = Y(t), yb = Y(b), s = yb > yt ? (Math.pow(yb, .56) - Math.pow(yt, .57)) * 1.14 : (Math.pow(yb, .65) - Math.pow(yt, .62)) * 1.14; return Math.abs(s) < .1 ? 0 : Math.abs(s > 0 ? s - .027 : s + .027) * 100; };
  const parse = s => { const n = (s.match(/[\d.]+/g) || []).map(Number); return n.length < 3 ? null : [n[0], n[1], n[2], n[3] === undefined ? 1 : n[3]]; };
  const ground = el => { const st = []; for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor); if (c && c[3] > 0) { st.push(c); if (c[3] >= 1) break; } } let o = [255, 255, 255]; for (const c of st.reverse()) o = o.map((v, i) => v * (1 - c[3]) + c[i] * c[3]); return o; };
  const out = [], seen = el => { const r = el.getBoundingClientRect(); return r.width > 1 && r.height > 1 && getComputedStyle(el).visibility !== 'hidden' && !el.closest('.sr,.skip'); };
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) { const t = w.currentNode.data.trim(), el = w.currentNode.parentElement; if (!t || !seen(el) || el.closest('option,datalist,script')) continue;
    const cs = getComputedStyle(el), px = parseFloat(cs.fontSize), v = lc(parse(cs.color), ground(el)), need = px >= 24 ? 45 : 60;
    if (v < need) out.push(`contrast ${v.toFixed(0)} < ${need}: ${t.slice(0, 40)}`);
    if (px < 13) out.push(`small text ${px}px: ${t.slice(0, 40)}`);
    if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth && getComputedStyle(el).display !== 'inline' && !el.closest('pre')) out.push(`clipped: ${t.slice(0, 40)}`); }
  document.querySelectorAll('button,input:not([type=radio]):not([type=checkbox]),select,textarea,.choice,.switch,summary,a.btn,.conn').forEach(el => { const r = el.getBoundingClientRect(); if (seen(el) && !el.classList.contains('peek') && (r.height < 43.5 || r.width < 43.5)) out.push(`target ${r.width.toFixed(0)}x${r.height.toFixed(0)}: ${el.textContent.slice(0, 30) || el.name}`); });
  if (document.documentElement.scrollWidth > innerWidth) out.push(`page scrolls sideways: ${document.documentElement.scrollWidth} > ${innerWidth}`);
  document.querySelectorAll('.btn,.input,.note,.say p,.aside-in').forEach(el => { const r = el.getBoundingClientRect(); if (seen(el) && (r.right > innerWidth + 1 || r.left < -1)) out.push(`off the edge: ${el.className}`); });
  return [...new Set(out)];
}"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path); ap.add_argument("--dark", action="store_true")
    ap.add_argument("--server", choices=("mock", "real"), default="mock")
    ap.add_argument("--width", type=int, default=1280); ap.add_argument("--height", type=int, default=800); ap.add_argument("--port", type=int, default=8791)
    o = ap.parse_args(); o.out.mkdir(parents=True, exist_ok=True)
    base = f"http://127.0.0.1:{o.port}"; found = []
    tag = f"{o.width}{'-dark' if o.dark else ''}"

    def serve(*flags):
        p = subprocess.Popen([sys.executable, str(HERE / f"{o.server}-server.py"), "--port", str(o.port), "--fast", *flags], stdout=subprocess.PIPE, text=True)
        p.stdout.readline(); return p

    with sync_playwright() as pw:
        br = pw.chromium.launch()
        def fresh():
            ctx = br.new_context(viewport={"width": o.width, "height": o.height}, color_scheme="dark" if o.dark else "light", timezone_id="America/New_York", locale="en-US")
            pg = ctx.new_page(); pg.set_default_timeout(8000)
            pg.on("console", lambda m: found.append(f"console: {m.text[:160]}") if m.type == "error" and "Failed to load resource" not in m.text and "ERR_" not in m.text else None)
            pg.on("pageerror", lambda e: found.append(f"script: {e}"))
            return ctx, pg
        ctx, pg = fresh(); n = [0]

        def snap(name, full=True, scroll=None):
            pg.wait_for_timeout(260); n[0] += 1
            if scroll: pg.locator(scroll).first.scroll_into_view_if_needed()
            if full:  # a window as tall as the page, so nothing sticky covers it
                tall = max(o.height, pg.evaluate("document.querySelector('.sheet')?.offsetHeight + (document.querySelector('.foot')?.offsetHeight || 0) + (innerWidth <= 820 ? document.querySelector('.rail').offsetHeight : 0)"))
                pg.set_viewport_size({"width": o.width, "height": int(tall)})
            pg.screenshot(path=str(o.out / f"{n[0]:02d}-{name}-{tag}.png"))
            pg.set_viewport_size({"width": o.width, "height": o.height})
            found.extend(f"{name}: {x}" for x in pg.evaluate(AUDIT))
        go = lambda i: (pg.goto(f"{base}/#/{i}"), pg.wait_for_timeout(150))
        fill = lambda k, v: (pg.locator(f'main [name="{k}"]:visible').last.fill(v), pg.locator(f'main [name="{k}"]:visible').last.press("Tab"), pg.wait_for_timeout(200))
        click = lambda t: pg.locator("main").get_by_role("button", name=t, exact=True).last.evaluate("e => { e.scrollIntoView({block: 'center'}); }") or pg.locator("main").get_by_role("button", name=t, exact=True).last.click()
        choose = lambda t: pg.locator("main .choice", has_text=t).first.evaluate("e => { e.scrollIntoView({block: 'center'}); e.click(); }")
        def need(cond, what):
            if not cond: found.append(f"WRONG: {what}"); print("WRONG", what)
        srv = serve()
        try:
            pg.goto(base); pg.wait_for_timeout(400); snap("not-signed-in", False)
            pg.goto(f"{base}/dev/reset"); pg.wait_for_selector("h1"); snap("start", False)
            pg.get_by_role("link", name="Start").click(); snap("about-empty")
            click("Continue"); snap("about-missing"); need("#/about" in pg.url, "an empty required field let the page go on")
            fill("owner_name", "Maya"); fill("location", "Port Ellery, Oregon")
            fill("household_members", "My husband Tomas and our daughter Iris (9). Iris is allergic to nuts.")
            pg.locator("main .chip", has_text="Plans and calendar").first.click()
            pg.locator("main .chip", has_text="Meals and shopping").first.click()
            snap("about")
            pg.reload(); pg.wait_for_selector("h1"); need(pg.locator('main [name="owner_name"]').input_value() == "Maya", "a reload lost the name")
            click("Continue"); snap("assistant-empty")
            click("Continue"); need("#/assistant" in pg.url, "empty assistant name let page go on")
            fill("system_name", "Hearth")
            choose("Dry"); pg.wait_for_timeout(150); need("Consider flowers" in pg.locator("aside").inner_text(), "voice sample did not change to dry")
            choose("Warm")
            fill("assistant_character", "No exclamation marks. If I am about to forget something, say so.")
            snap("assistant")
            click("Continue"); snap("claude")
            click("Continue"); need("#/claude" in pg.url, "went on without a Claude sign-in"); snap("claude-missing")
            pg.locator("main summary", has_text="Choose the models").click(); pg.wait_for_timeout(150)
            with ctx.expect_page(): click("Sign in to Claude")
            pg.wait_for_selector("#claude-code"); pg.fill("#claude-code", "wrong"); click("Finish sign-in"); pg.wait_for_selector(".note.is-bad"); snap("claude-wrong-code")
            pg.fill("#claude-code", "example"); click("Finish sign-in"); pg.wait_for_selector("text=Signed in to Claude"); snap("claude-done")
            click("Continue"); snap("discord-1-token")
            fill("discord_bot_token", "bad-example"); pg.wait_for_selector(".note.is-bad"); snap("discord-refused")
            click("Replace Bot token"); fill("discord_bot_token", "nointent-example"); pg.wait_for_selector(".note.is-warn"); snap("discord-intent-off")
            click("Replace Bot token"); fill("discord_bot_token", "example-1"); pg.wait_for_selector("text=Your bot answered"); pg.wait_for_timeout(500); snap("discord-2-invite")
            pg.request.get(f"{base}/dev/join"); pg.wait_for_selector("text=Choose a channel", state="attached", timeout=9000); pg.wait_for_timeout(300); snap("discord-3-channels")
            click("Create #signals"); pg.wait_for_selector("text=Is this you?"); snap("discord-4-owner")
            click("Yes, that is me"); pg.wait_for_selector("text=That is you."); snap("discord-done")
            click("Continue"); pg.wait_for_url("**/#/agents")
            pg.locator(".switch").first.click()
            click("Add another agent")
            pg.locator('main [name="new_agent_name"]').fill("Ledger")
            pg.locator('main [name="new_agent_job"]').fill("Keep the books and list unpaid invoices.")
            click("Add Ledger"); pg.wait_for_timeout(200); need("Ledger" in pg.locator("main").inner_text(), "extra agent was not added")
            snap("agents")
            click("Continue"); pg.wait_for_url("**/#/connect"); snap("connect")
            go("limits"); fill("cost_daily_limit", "none"); snap("limits-error"); fill("cost_daily_limit", "25"); pg.locator("main summary").click(); snap("limits")
            go("mail"); snap("mail-off"); choose("Gmail"); snap("mail-gmail"); click("Save and test"); snap("mail-missing")
            fill("mail_address", "alex@example.com"); fill("mail_password", "bad"); click("Save and test"); pg.wait_for_selector(".note.is-bad"); snap("mail-refused")
            click("Replace App password"); fill("mail_password", "example"); choose("Read, and write drafts"); pg.wait_for_timeout(200); click("Save and test"); pg.wait_for_selector(".note.is-ok"); snap("mail-connected"); click("Done"); pg.wait_for_url("**/#/connect")
            go("mail"); choose("Other"); snap("mail-other"); choose("Gmail"); pg.wait_for_timeout(200)
            go("calendar"); choose("A private"); snap("calendar-link"); choose("CalDAV"); snap("calendar-caldav"); choose("Sign in with Google"); snap("calendar-google")
            click("Sign in with Google"); pg.wait_for_timeout(300); need(pg.locator(".err:visible").count() == 2, "Google sign-in began without a client")
            fill("google_client_id", "example-client"); fill("google_client_secret", "example"); pg.locator(".switch").click(); pg.wait_for_timeout(200)
            with ctx.expect_page() as gp: click("Sign in with Google")
            g = gp.value; g.wait_for_selector("#go"); pg.wait_for_timeout(200); snap("calendar-waiting", scroll=".waiting"); g.click("#go"); g.wait_for_selector("h1"); g.screenshot(path=str(o.out / f"google-return-{tag}.png")); g.close()
            pg.bring_to_front(); pg.wait_for_selector("text=Signed in with Google"); snap("calendar-signed-in"); click("Save and test"); pg.wait_for_selector(".note.is-ok")
            for i in ("home_assistant", "alerts", "github"): go(i); snap(i)
            go("home_assistant"); fill("ha_url", "homeassistant.local"); snap("home-error"); fill("ha_url", "http://homeassistant.local:8123"); fill("ha_token", "bad"); click("Save and test"); pg.wait_for_selector(".note.is-bad"); click("Keep it anyway"); pg.wait_for_url("**/#/connect"); snap("connect-mixed")
            go("review"); snap("review")
            srv.terminate(); srv.wait(); pg.wait_for_timeout(200); go("limits"); fill("cost_monthly_limit", "400"); pg.wait_for_selector(".banner:visible"); snap("offline", False); need(pg.locator('main [name="cost_monthly_limit"]').input_value() == "400", "an unsaved value was lost"); ctx.close()
            srv = serve("--filled", "--fail"); ctx, pg = fresh(); pg.goto(f"{base}/dev/reset"); pg.wait_for_selector("h1"); snap("welcome-back", False)
            go("review"); click("Install Karakos"); pg.wait_for_timeout(700); snap("installing", False); pg.wait_for_selector("text=The installation stopped"); pg.locator("main summary").click(); snap("install-failed"); ctx.close(); srv.terminate(); srv.wait()
            srv = serve("--filled"); ctx, pg = fresh(); pg.goto(f"{base}/dev/reset"); pg.wait_for_selector("h1"); go("review"); click("Install Karakos"); pg.wait_for_timeout(500); pg.reload(); pg.wait_for_selector("#pw", timeout=15000); pg.wait_for_timeout(400); snap("done", False)
            need("password" in pg.locator("#pw").inner_text(), "no password on the last page")
            if o.server == "mock":
                need("Good evening, Maya" in pg.locator("main").inner_text(), "no greeting quote on the last page")
            pg.on("dialog", lambda d: d.accept()); pg.reload(); pg.wait_for_selector("text=shown once already"); snap("done-again", False); ctx.close(); srv.terminate(); srv.wait()
            if o.server == "mock":
                srv = serve("--filled", "--port-taken"); ctx, pg = fresh(); pg.goto(f"{base}/dev/reset"); pg.wait_for_selector("h1"); go("review"); pg.wait_for_selector("text=is already in use", timeout=8000); snap("review-port-taken"); need("Choose a different port" in pg.locator("main").inner_text(), "port question missing on review"); ctx.close(); srv.terminate(); srv.wait()
                srv = serve("--filled", "--no-greeting"); ctx, pg = fresh(); pg.goto(f"{base}/dev/reset"); pg.wait_for_selector("h1"); go("review"); click("Install Karakos"); pg.wait_for_timeout(500); pg.reload(); pg.wait_for_selector("#pw", timeout=15000); pg.wait_for_timeout(400); snap("done-no-greeting", False); need("Good evening, Maya" not in pg.locator("main").inner_text(), "greeting appeared with --no-greeting"); ctx.close(); srv.terminate(); srv.wait()
                srv = serve("--filled", "--extra-agent-failed"); ctx, pg = fresh(); pg.goto(f"{base}/dev/reset"); pg.wait_for_selector("h1"); go("review"); click("Install Karakos"); pg.wait_for_timeout(500); pg.reload(); pg.wait_for_selector("#pw", timeout=15000); pg.wait_for_selector("text=Some extra agents were not finished", timeout=8000); pg.wait_for_timeout(400); snap("done-extra-agent-failed", False); need("Ledger was not made" in pg.locator("main").inner_text(), "failed extra agent missing on last page"); ctx.close(); srv.terminate(); srv.wait()
        finally:
            srv.terminate(); br.close()
    for x in dict.fromkeys(found): print(" -", x)
    print(f"{tag}: {n[0]} screens, {len(set(found))} findings"); return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
