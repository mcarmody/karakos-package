#!/usr/bin/env python3
"""Draws the app windows to PNG and checks them against APP-WINDOWS.md.

    python3 docs/design/installer/render.py OUT_DIR [--mac-font F --win-font F --win-bold F]

Fails when a string is missing from the document, a line is clipped, or a window's
content runs past its edge. The two fonts are stand-ins and are not in the repository.
"""
import argparse, base64, functools, http.server, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
ap = argparse.ArgumentParser(); ap.add_argument("out", type=Path)
for a in ("--mac-font", "--win-font", "--win-bold"): ap.add_argument(a, type=Path)
o = ap.parse_args(); o.out.mkdir(parents=True, exist_ok=True)
class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=ROOT)); threading.Thread(target=srv.serve_forever, daemon=True).start()
face = lambda n, f, w: f'@font-face{{font-family:"{n}";font-weight:{w};src:url(data:font/ttf;base64,{base64.b64encode(f.read_bytes()).decode()})}}' if f else ""
bad = []
with sync_playwright() as pw:
    b = pw.chromium.launch(); pg = b.new_page(viewport={"width": 1780, "height": 900}, device_scale_factor=2)
    pg.on("pageerror", lambda e: bad.append(str(e))); pg.goto(f"http://127.0.0.1:{srv.server_port}/docs/design/installer/native.html"); pg.wait_for_selector(".board")
    pg.add_style_tag(content=face("Inter Drawn", o.mac_font, "100 900") + face("Selawik Drawn", o.win_font, "400") + face("Selawik Drawn", o.win_bold, "600")); pg.wait_for_timeout(500)
    doc = " ".join((ROOT / "docs/design/installer/APP-WINDOWS.md").read_text().replace("`", "").split()) if (ROOT / "docs/design/installer/APP-WINDOWS.md").exists() else ""
    for t in pg.evaluate("""() => { const out = []; const walk = x => { if (typeof x === 'string') out.push(x); else if (x && typeof x === 'object') Object.values(x).forEach(walk); }; walk(window.copy); return [...new Set(out)]; }"""):
        if all(x not in doc for x in [" ".join(t.split())]) and t not in ("done", "now", "slider", "step", "check", "radio", "num"): bad.append(f"not in APP-WINDOWS.md: {t}")
    bad += pg.evaluate("""() => [...document.querySelectorAll('.mac,.win')].flatMap(w => { const end = w.querySelector('.end').getBoundingClientRect(), box = w.getBoundingClientRect(), out = [];
      const last = w.querySelector('.txt'); if (last) { const k = last.lastElementChild.getBoundingClientRect(); if (k.bottom > end.top - 6) out.push(`${w.id}: text ${Math.round(k.bottom - end.top)} px into the buttons`); }
      if (end.bottom > box.bottom + 1) out.push(`${w.id}: buttons past the edge by ${Math.round(end.bottom - box.bottom)}`);
      w.querySelectorAll('.b').forEach(x => { if (x.scrollWidth > x.clientWidth || x.getBoundingClientRect().height > 30) out.push(`${w.id}: button ${x.textContent}`); }); return out; })""")
    for i, name in enumerate(("mac-windows", "windows-windows", "mac-menu-bar", "windows-tray")): pg.locator(".board").nth(i).screenshot(path=str(o.out / f"{name}.png"))
    pg.evaluate("document.body.classList.add('dark')"); pg.locator("#mac-size").screenshot(path=str(o.out / "mac-size-dark.png")); pg.locator("#mac-progress").screenshot(path=str(o.out / "mac-progress-dark.png")); b.close()
print("\n".join(bad) or "app windows: no findings"); sys.exit(bool(bad))
