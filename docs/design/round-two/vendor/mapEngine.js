// The memory map engine, plain JavaScript.
// The memory map: draws the household graph on one canvas and reports what is touched. No React and no fetching here.
//
// Every entity is a disc and every fact is one dot in it; dot 0, the newest, is in the center. A disc is drawn
// solid until its dots are far enough apart to see. When a memory read is shown, the facts it found glow in the
// one accent color and the rest of the map goes dark.

                                                                                                    
                                                                                                          
/** place = the fact's number in its entity's disc; null when it has none. */
                   
                                                                              
                                              
                            
  
                                                            
                                                                                  

export const GROUPS                                                    = [
  { name: "People", color: "#e66f9b", types: ["Person", "Agent", "NPC", "Faction"] },
  { name: "Work", color: "#3987e5", types: ["Project", "Concept", "Campaign"] },
  { name: "Things", color: "#137a55", types: ["Service", "Device", "Account", "Plant"] },
  { name: "Places", color: "#9a9284", types: ["Organization", "Location"] },
];
const ACCENT = "#ffb454";
const INK = "#f2e3d1";
const GOLDEN = Math.PI * (3 - Math.sqrt(5));
const MAX_ZOOM = 9;

export function groupOf(type        )        {
  return GROUPS.find((g) => g.types.includes(type))?.name ?? "Things";
}

/** World radius of a disc. The server-side radius must agree with it. */
export function radius(facts        )         {
  return 1.9 * Math.sqrt(facts + 1) + 1.5;
}

/** Where fact `place` of an entity sits, measured from the center of its disc. */
export function factSpot(place        , facts        )                   {
  const r = (radius(facts) - 1.2) * Math.sqrt((place + 0.5) / Math.max(facts, 1));
  return [r * Math.cos(place * GOLDEN), r * Math.sin(place * GOLDEN)];
}

/** The fact under a point given from the center of the disc, or null. */
export function factAt(dx        , dy        , facts        , reach        )                {
  let best                = null;
  let near = reach * reach;
  for (let i = 0; i < facts; i++) {
    const [x, y] = factSpot(i, facts);
    const d = (x - dx) ** 2 + (y - dy) ** 2;
    if (d < near) { near = d; best = i; }
  }
  return best;
}

                                                                                                                                                   
                                                

                         
                                                 
                                               
                                                                  
                               
                                  
              
                         
                             
                  
  

export function createMap(
  canvas                   ,
  data         ,
  on   
                                    
                                              
                                                                                          
   ,
)            {
  const ctx = canvas.getContext("2d") ;
  const still = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const colors = new Map(GROUPS.map((g) => [g.name, g.color]));
  const nodes      = data.nodes.map(([id, type, name, facts, x, y]) => {
    const group = groupOf(type);
    return { id, name, group, color: colors.get(group) , facts, x, y, r: radius(facts), near: [], loose: true };
  }).sort((a, b) => b.r - a.r);
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const lines = (pairs                                                  ) => {
    const p = new Path2D();
    for (const [a, b] of pairs) {
      const s = byId.get(a), t = byId.get(b);
      if (s && t) { p.moveTo(s.x, s.y); p.lineTo(t.x, t.y); }
    }
    return p;
  };
  for (const [a, b] of [...data.edges, ...data.shared]) {
    const s = byId.get(a), t = byId.get(b);
    if (s && t) { s.near.push(b); t.near.push(a); s.loose = t.loose = false; }
  }
  const edgePath = lines(data.edges);

  let W = 0, H = 0, dpr = 1;
  let inset         = { top: 0, right: 0, bottom: 0, left: 0 };
  let view       = { x: 0, y: 0, k: 0.2 };
  let goal                                                          = null;
  let selected           = null, selPath                = null, selNear = new Set        ();
  let marked                                 = null;
  let hovered           = null;
  let group               = null;
  let lit                                                                                             = null;
  let frame = 0, touched = false;

  const ask = () => { if (!frame) frame = requestAnimationFrame(draw); };
  const middle = () => [(inset.left + W - inset.right) / 2, (inset.top + H - inset.bottom) / 2];
  const sx = (x        ) => (x - view.x) * view.k + middle()[0];
  const sy = (y        ) => (y - view.y) * view.k + middle()[1];
  const world = (px        , py        ) => [(px - middle()[0]) / view.k + view.x, (py - middle()[1]) / view.k + view.y];

  function frameOn(list                                       , most        )       {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const n of list) {
      x0 = Math.min(x0, n.x - n.r); x1 = Math.max(x1, n.x + n.r);
      y0 = Math.min(y0, n.y - n.r); y1 = Math.max(y1, n.y + n.r);
    }
    const w = Math.max(W - inset.left - inset.right - 48, 60), h = Math.max(H - inset.top - inset.bottom - 48, 60);
    return { x: (x0 + x1) / 2, y: (y0 + y1) / 2, k: Math.min(w / Math.max(x1 - x0, 1), h / Math.max(y1 - y0, 1), most) };
  }
  // The start view: the well-connected middle, which is where the large discs are. The rim is one pinch away.
  function home()       {
    return frameOn(nodes.filter((n) => !n.loose).slice(0, W < 700 ? 70 : 260), 2);
  }
  function fly(to      ) {
    if (still || !W) { view = to; goal = null; } else goal = { from: { ...view }, to, t0: performance.now(), ms: 650 };
    ask();
  }

  function disc(n   , alpha        ) {
    const x = sx(n.x), y = sy(n.y), r = n.r * view.k;
    if (x + r < 0 || y + r < 0 || x - r > W || y - r > H) return;
    const gap = 3.35 * view.k;                          // screen distance between two facts
    const dots = n.facts > 0 ? Math.min(Math.max((gap - 1.7) / 1.6, 0), 1) : 0;
    ctx.fillStyle = n.color;
    if (r < 0.9) { ctx.globalAlpha = alpha * 0.75; ctx.fillRect(x - 0.8, y - 0.8, 1.6, 1.6); return; }
    ctx.globalAlpha = alpha * (n.facts ? 0.85 - 0.71 * dots : 0.45);
    ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.fill();
    if (!dots) return;
    const q = Math.min(gap * 0.3, 6);
    const steps = 5;
    for (let s = 0; s < steps; s++) {                   // newest in the center and brightest
      const a = Math.floor((n.facts * s) / steps), b = Math.floor((n.facts * (s + 1)) / steps);
      ctx.globalAlpha = alpha * dots * (0.95 - s * 0.14);
      ctx.beginPath();
      for (let i = a; i < b; i++) {
        const [fx, fy] = factSpot(i, n.facts);
        const px = x + fx * view.k, py = y + fy * view.k;
        if (px < -8 || py < -8 || px > W + 8 || py > H + 8) continue;
        if (q < 1.3) ctx.rect(px - q, py - q, q * 2, q * 2);
        else { ctx.moveTo(px + q, py); ctx.arc(px, py, q, 0, 7); }
      }
      ctx.fill();
    }
  }

  function label(n   , boxes            , alpha        , force         ) {
    let x = sx(n.x);
    const y = sy(n.y), r = n.r * view.k;
    if (x < -60 || x > W + 60 || y < -20 || y > H + 20) return;
    const size = Math.round(Math.min(Math.max(11, r * 0.32), 20));
    ctx.font = `${n === selected ? 600 : 500} ${size}px ${getComputedStyle(canvas).fontFamily || "sans-serif"}`;
    const text = n.name.length > 30 ? `${n.name.slice(0, 29)}…` : n.name;
    const w = ctx.measureText(text).width;
    if (x > 0 && x < W - inset.right) x = Math.min(Math.max(x, w / 2 + 6), W - inset.right - w / 2 - 6);   // no cut-off names
    const dotsOut = 3.35 * view.k > 1.7;
    const inside = w < r * 1.7 && !dotsOut;
    const ty = inside ? y : y + r + size * 0.75 + 2;
    const box = [x - w / 2 - 4, ty - size * 0.65, x + w / 2 + 4, ty + size * 0.65];
    if (!force && boxes.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) return;
    boxes.push(box);
    ctx.globalAlpha = alpha;
    ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.lineJoin = "round";
    if (inside) ctx.fillStyle = "#0f0d0c";
    else { ctx.strokeStyle = "#0f0d0c"; ctx.lineWidth = 3.5; ctx.strokeText(text, x, ty); ctx.fillStyle = INK; }
    ctx.fillText(text, x, ty);
  }

  function path(p        , style        , alpha        , width        ) {
    ctx.save();
    const [mx, my] = middle();
    ctx.translate(mx, my); ctx.scale(view.k, view.k); ctx.translate(-view.x, -view.y);
    ctx.strokeStyle = style; ctx.globalAlpha = alpha; ctx.lineWidth = width / view.k;
    ctx.stroke(p);
    ctx.restore();
  }

  function draw(now        ) {
    frame = 0;
    if (goal) {
      const t = Math.min((now - goal.t0) / goal.ms, 1), e = t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2;
      const { from: a, to: b } = goal;
      view = { x: a.x + (b.x - a.x) * e, y: a.y + (b.y - a.y) * e, k: a.k * (b.k / a.k) ** e };
      if (t < 1) ask(); else goal = null;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.globalAlpha = 1; ctx.clearRect(0, 0, W, H);
    const focus = !!(lit || selected || group);
    path(edgePath, INK, focus ? 0.022 : 0.075, 1);
    if (selPath && !lit) path(selPath, INK, 0.34, 1);
    if (lit) path(lit.links, ACCENT, 0.5, 1.4);

    const strength = (n   ) => {
      if (n === selected) return 1;
      if (lit) return lit.ent.has(n.id) || lit.facts.has(n.id) ? 0.5 : 0.13;
      if (selected) return selNear.has(n.id) ? 0.85 : 0.13;
      if (group) return n.group === group ? 1 : 0.09;
      return n.loose ? 0.5 : 1;
    };
    for (let i = nodes.length - 1; i >= 0; i--) disc(nodes[i], strength(nodes[i]));

    if (lit) {
      for (const [id, rel] of lit.ent) {
        const n = byId.get(id); if (!n) continue;
        ctx.globalAlpha = 0.35 + 0.65 * rel; ctx.strokeStyle = ACCENT; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(sx(n.x), sy(n.y), n.r * view.k + 3, 0, 7); ctx.stroke();
      }
      ctx.fillStyle = ACCENT;
      for (const [id, found] of lit.facts) {
        const n = byId.get(id); if (!n) continue;
        for (const [place, rel] of found) {
          const [fx, fy] = factSpot(place, n.facts);
          const x = sx(n.x + fx), y = sy(n.y + fy), q = Math.max(1.6 + 1.6 * rel, Math.min(view.k, 6) * 1.1);
          ctx.globalAlpha = 0.1 + 0.16 * rel; ctx.beginPath(); ctx.arc(x, y, q * 3, 0, 7); ctx.fill();
          ctx.globalAlpha = 0.45 + 0.55 * rel; ctx.beginPath(); ctx.arc(x, y, q, 0, 7); ctx.fill();
        }
      }
    }
    if (marked) {
      const [fx, fy] = factSpot(marked.place, marked.n.facts);
      ctx.globalAlpha = 1; ctx.strokeStyle = lit ? ACCENT : INK; ctx.lineWidth = 1.8;
      ctx.beginPath(); ctx.arc(sx(marked.n.x + fx), sy(marked.n.y + fy), Math.max(6, view.k * 1.9), 0, 7); ctx.stroke();
    }

    const boxes             = [];
    if (selected) label(selected, boxes, 1, true);
    if (hovered && hovered !== selected) label(hovered, boxes, 1, true);
    if (lit) for (const [id] of [...lit.ent].sort((a, b) => b[1] - a[1])) { const n = byId.get(id); if (n && n !== selected && n !== hovered) label(n, boxes, 1, false); }
    let tried = 0;
    for (const n of nodes) {                            // largest first; a label that would cover another is left out
      if (n === selected || n === hovered || lit?.ent.has(n.id)) continue;
      if (!lit && !(selected && selNear.has(n.id)) && !(group === n.group) && n.r * view.k < 3.5) continue;
      if (++tried > 700) break;
      const s = strength(n);
      if (s >= 0.4 && !(lit && s < 1 && !lit.facts.has(n.id))) label(n, boxes, 0.92, false);
    }
    ctx.globalAlpha = 1;
  }

  function hit(px        , py        , slack        )           {
    const [x, y] = world(px, py);
    let best           = null, near = slack / view.k;
    for (const n of nodes) {
      const d = Math.hypot(n.x - x, n.y - y) - n.r;
      if (d < near) { near = d; best = n; }
    }
    return best;
  }
  const factUnder = (n   , px        , py        ) => {
    if (3.35 * view.k < 5) return null;                 // dots too close together to point at one
    const [x, y] = world(px, py);
    return factAt(x - n.x, y - n.y, n.facts, Math.max(1.9, 9 / view.k));
  };
  function zoomAt(px        , py        , by        ) {
    goal = null; touched = true;
    const [x, y] = world(px, py);
    const k = Math.min(Math.max(view.k * by, Math.min(W, H) / 7000), MAX_ZOOM);
    view = { k, x: x - (px - middle()[0]) / k, y: y - (py - middle()[1]) / k };
    ask();
  }

  const fingers = new Map                          ();
  let moved = 0;
  const at = (e                           )                   => {
    const b = canvas.getBoundingClientRect();
    return [e.clientX - b.left, e.clientY - b.top];
  };
  const down = (e              ) => {
    canvas.setPointerCapture(e.pointerId);
    if (!fingers.size) moved = 0; else moved = 99;
    fingers.set(e.pointerId, at(e));
    goal = null;
  };
  const move = (e              ) => {
    const p = at(e), old = fingers.get(e.pointerId);
    if (!old) {
      if (e.pointerType !== "mouse") return;
      const n = hit(p[0], p[1], 6);
      if (n !== hovered) { hovered = n; ask(); }
      canvas.style.cursor = n ? "pointer" : "grab";
      on.hover(n ? { entity: n.id, place: factUnder(n, p[0], p[1]), x: p[0], y: p[1] } : null);
      return;
    }
    const others = [...fingers].filter(([id]) => id !== e.pointerId).map(([, q]) => q);
    if (others.length) {
      const o = others[0];
      const before = Math.hypot(old[0] - o[0], old[1] - o[1]), after = Math.hypot(p[0] - o[0], p[1] - o[1]);
      zoomAt((p[0] + o[0]) / 2, (p[1] + o[1]) / 2, after / Math.max(before, 1));
      view.x -= (p[0] - old[0]) / 2 / view.k; view.y -= (p[1] - old[1]) / 2 / view.k;
    } else {
      moved += Math.hypot(p[0] - old[0], p[1] - old[1]);
      if (moved > 5) { touched = true; view.x -= (p[0] - old[0]) / view.k; view.y -= (p[1] - old[1]) / view.k; canvas.style.cursor = "grabbing"; }
    }
    fingers.set(e.pointerId, p);
    ask();
  };
  const up = (e              ) => {
    if (!fingers.delete(e.pointerId) || e.type === "pointercancel" || fingers.size || moved > 5) return;
    const p = at(e), n = hit(p[0], p[1], e.pointerType === "mouse" ? 6 : 18);
    const place = n ? factUnder(n, p[0], p[1]) : null;
    if (n && place !== null) on.fact(n.id, place); else on.select(n?.id ?? null);
  };
  const leave = () => { if (hovered) { hovered = null; ask(); } on.hover(null); };
  const wheel = (e            ) => { e.preventDefault(); const p = at(e); zoomAt(p[0], p[1], Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0016))); };
  canvas.addEventListener("pointerdown", down);
  canvas.addEventListener("pointermove", move);
  canvas.addEventListener("pointerup", up);
  canvas.addEventListener("pointercancel", up);
  canvas.addEventListener("pointerleave", leave);
  canvas.addEventListener("wheel", wheel, { passive: false });
  canvas.style.touchAction = "none";
  canvas.style.cursor = "grab";

  const size = () => {
    const b = canvas.getBoundingClientRect();
    if (!b.width || !b.height) return;
    W = b.width; H = b.height; dpr = Math.min(devicePixelRatio || 1, 2);
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    if (!touched && !selected && !lit) { view = home(); goal = null; }
    ask();
  };
  const watch = new ResizeObserver(size);
  watch.observe(canvas);
  size();

  return {
    select(id, go = true) {
      selected = id === null ? null : byId.get(id) ?? null;
      if (marked && marked.n !== selected) marked = null;
      selNear = new Set(selected?.near);
      selPath = selected ? lines(selected.near.map((o) => [selected .id, o]         )) : null;
      if (selected && go) fly(frameOn([selected], Math.min(Math.max(2.2, 60 / selected.r), 4)));
      ask();
    },
    mark(entity, place, go = false) {
      const n = byId.get(entity);
      marked = n && place !== null ? { n, place } : null;
      if (marked && go) {
        const [fx, fy] = factSpot(place , marked.n.facts);
        fly({ x: marked.n.x + fx, y: marked.n.y + fy, k: Math.max(view.k, 3.2) });
      }
      ask();
    },
    light(l) {
      if (!l) { lit = null; ask(); return; }
      const facts = new Map                            ();
      for (const f of l.facts) if (f.entity !== null && f.place !== null) facts.set(f.entity, [...(facts.get(f.entity) ?? []), [f.place, f.relevance]]);
      lit = { ent: new Map(l.entities), facts, links: lines(l.links) };
      touched = true;
      const on = [...(lit.ent.size ? lit.ent : facts).keys()].map((i) => byId.get(i)).filter((n)         => !!n);
      if (on.length) fly(frameOn(on, 2.2));
      ask();
    },
    only(g) { group = g; ask(); },
    fit() { touched = false; fly(home()); },
    zoom(by) { zoomAt(...(middle()                    ), by); },
    setInsets(i) { inset = i; if (!touched && !selected && !lit) view = home(); ask(); },
    destroy() {
      cancelAnimationFrame(frame); watch.disconnect();
      canvas.removeEventListener("pointerdown", down); canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerup", up); canvas.removeEventListener("pointercancel", up);
      canvas.removeEventListener("pointerleave", leave); canvas.removeEventListener("wheel", wheel);
    },
  };
}
