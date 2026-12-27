#!/usr/bin/env python3
"""shot.py PAGE OUT [--sel CSS] [--size WxH] [--dark] [--full] [--scale N]: one picture while drawing. render.py does the real run."""
import argparse, functools, http.server, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
a = argparse.ArgumentParser(); a.add_argument("page"); a.add_argument("out"); a.add_argument("--sel"); a.add_argument("--size", default="1280x800"); a.add_argument("--dark", action="store_true"); a.add_argument("--full", action="store_true"); a.add_argument("--scale", type=float, default=1); o = a.parse_args()
class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *x): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=str(Path(__file__).parent))); threading.Thread(target=srv.serve_forever, daemon=True).start()
w, h = map(int, o.size.split("x"))
with sync_playwright() as p:
    b = p.chromium.launch(); g = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=o.scale, color_scheme="dark" if o.dark else "light")
    g.on("pageerror", lambda e: print("ERR", e)); g.on("console", lambda m: m.type == "error" and print("CON", m.text))
    g.goto(f"http://127.0.0.1:{srv.server_port}/{o.page}"); g.wait_for_selector("[data-ready]", timeout=8000); g.evaluate("document.fonts.ready"); g.wait_for_timeout(500)
    if o.dark: g.evaluate("document.body.classList.add('dark')")
    (g.locator(o.sel) if o.sel else g).screenshot(path=o.out, **({} if o.sel else {"full_page": o.full})); b.close()
