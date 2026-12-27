#!/usr/bin/env python3
"""render.py [NAME-PREFIX]: every frame to renders/, with checks for page errors, sideways scroll, clipped text, contrast (APCA) and touch targets."""
import functools, http.server, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
HERE = Path(__file__).parent; OUT = HERE / "renders"; OUT.mkdir(exist_ok=True); only = sys.argv[1] if len(sys.argv) > 1 else ""
D, P, S = (1280, 800), (390, 844), (390, 664)
F = []
for b in ("mac-install", "mac-folders", "win", "menus"): F += [(f"app-{b}", "native.html", (1800, 1000), 0, f"#b-{b}"), (f"app-{b}-dark", "native.html", (1800, 1000), 1, f"#b-{b}")]
for x in ("start", "about", "assistant", "claude", "agents", "connect", "review", "done", "elsewhere"): F += [(f"setup-{x}", f"wizard.html?p={x}", D, 0, 0), (f"setup-{x}-phone", f"wizard.html?p={x}", P, 0, 0)]
for x in ("start", "assistant", "agents"): F += [(f"setup-{x}-dark", f"wizard.html?p={x}", D, 1, 0)]
for x in ("ask", "ask-key", "ask-pick", "ask-wait", "ask-ok", "ask-no", "ask-old", "ask-nokey", "ask-fail"): F += [(f"answer-{x}", f"wizard.html?p={x}", S, 0, 0)]
F += [("answer-ask-dark", "wizard.html?p=ask", S, 1, 0), ("answer-ask-desktop", "wizard.html?p=ask", D, 0, 0)]
for pg, states in {"chat": ("", "ask", "first", "offline", "fail", "channels"), "memory": ("", "entity", "read", "how", "fresh"), "folders": ("", "ask", "empty", "local", "stop")}.items():
    for s in states: F += [(f"dash-{pg}{'-' + s if s else ''}{t}", f"dash.html?p={pg}&s={s}", z, 0, 0) for t, z in (("", D), ("-phone", P))]
for q in ("chat", "chat&s=ask", "chat&s=offline", "chat&s=fail", "folders&s=ask", "folders&s=stop"): F += [(f"dash-{q.replace('&s=', '-')}-night", f"dash.html?p={q}&hour=night", P, 0, 0)]
F += [("dash-chat-night-desktop", "dash.html?p=chat&hour=night", D, 0, 0)]
for x in ("compare", "states", "folders"): F += [(f"discord-{x}", f"discord.html?p={x}", (1180, 900), 0, ".board")]
F += [("discord-phone", "discord.html?p=phone", P, 0, 0)]
JS = r"""([web, touch, root]) => { const lin=c=>Math.pow(c/255,2.4), Y=([r,g,b])=>.2126729*lin(r)+.7151522*lin(g)+.072175*lin(b);
 const apca=(t,b)=>{const k=y=>y>.022?y:y+Math.pow(.022-y,1.414);const a=k(Y(t)),c=k(Y(b));const S=c>a?(Math.pow(c,.56)-Math.pow(a,.57))*1.14:(Math.pow(c,.65)-Math.pow(a,.62))*1.14;return Math.abs(S)<.1?0:Math.abs(Math.round((S>0?S-.027:S+.027)*100));};
 const cv=document.createElement('canvas').getContext('2d',{willReadFrequently:true}); const parse=s=>{cv.clearRect(0,0,1,1);cv.fillStyle='#000';cv.fillStyle=s;cv.fillRect(0,0,1,1);const d=cv.getImageData(0,0,1,1).data;return[d[0],d[1],d[2],d[3]/255]};
 const bg=e=>{const L=[];while(e){const c=getComputedStyle(e);if(c.backgroundImage!=='none')return null;const k=parse(c.backgroundColor);if(k[3]>0){L.push(k);if(k[3]>.99)break}e=e.parentElement}let o=[255,255,255];for(const k of L.reverse())o=o.map((v,i)=>v*(1-k[3])+k[i]*k[3]);return o};
 const out=[];let n=0; if(document.documentElement.scrollWidth>innerWidth+1&&web)out.push('SIDEWAYS '+document.documentElement.scrollWidth);
 const modal=document.querySelector('.scrim');
 for(const e of document.querySelectorAll((root||"body")+" *")){const own=[...e.childNodes].some(t=>t.nodeType===3&&t.textContent.trim());const r=e.getBoundingClientRect();if(!r.width||!own||e.closest('svg,figcaption'))continue;const c=getComputedStyle(e);if(c.visibility==='hidden')continue;const px=parseFloat(c.fontSize),t=e.textContent.trim().slice(0,34);n++;
  if(e.scrollWidth>e.clientWidth+1&&c.display!=='inline'&&c.overflowX!=='visible')out.push(`CLIP "${t}" ${e.scrollWidth}>${e.clientWidth}`);
  if(web&&r.right>innerWidth+1)out.push(`OFF "${t}"`);
  if(px<11)out.push(`TINY ${px} "${t}"`);
  const b=bg(e);if(!b)continue;const f=parse(c.color),m=f.slice(0,3).map((v,i)=>v*f[3]+b[i]*(1-f[3]));const lc=apca(m,b),need=px>=24?45:px>=14?60:75;if(lc<need)out.push(`LC ${lc}<${need} ${px}px "${t}"`);}
 if(touch)for(const e of document.querySelectorAll('button,a[href],input:not([type=radio]):not([type=checkbox]),select,textarea,summary')){const r=e.getBoundingClientRect();if(r.width&&(r.height<43.5||r.width<43.5))out.push(`TARGET ${Math.round(r.width)}x${Math.round(r.height)} "${(e.textContent||e.placeholder||'').slice(0,24)}"`)}
 return [n,out]}"""
class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *x): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=str(HERE))); threading.Thread(target=srv.serve_forever, daemon=True).start()
total = bad = count = 0; seen = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, page, (w, h), dark, sel in F:
        if not name.startswith(only): continue
        g = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if w == 390 else 1, color_scheme="dark" if dark else "light"); err = []
        g.on("pageerror", lambda e: err.append(f"ERR {e}")); g.on("console", lambda m: m.type == "error" and err.append(f"CON {m.text}"))
        g.goto(f"http://127.0.0.1:{srv.server_port}/{page}"); g.wait_for_selector("[data-ready]", timeout=15000); g.evaluate("document.fonts.ready")
        if dark and page.startswith("native"): g.evaluate("document.body.classList.add('dark')")
        g.wait_for_timeout(350); web = w == 390 or page.startswith(("wizard", "dash")); web = web and not page.startswith("discord")
        n, o = g.evaluate(JS, [web, web and w == 390, sel or None]); total += n; count += 1
        o = ([x for x in o if not x.startswith(('LC', 'TINY'))] if page.startswith('discord') else o)  # Discord picks its own colours and sizes
        for x in err + o: seen.setdefault(x, []).append(name)
        (g.locator(sel) if sel else g).screenshot(path=str(OUT / f"{name}.png")); g.close()
    b.close()
for x, names in seen.items(): print(f"{x}  <- {', '.join(names[:4])}{' +' + str(len(names) - 4) if len(names) > 4 else ''}")
print(f"{count} frames, {total} text boxes measured, {len(seen)} distinct findings")
