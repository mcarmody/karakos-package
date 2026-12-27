// The memory map engine, ported from docs/design/round-two/vendor/mapEngine.js.
// Draws the graph on one canvas and reports what is touched. No React and no fetching here.
//
// Every entity is a disc and every fact is one dot in it; dot 0, the newest, is in the center.
// A disc is drawn solid until its dots are far enough apart to see. When a memory read is shown,
// the facts it found glow in the one accent color and the rest of the map goes dark.

export type MapGroupName = "People" | "Work" | "Things" | "Places";

export interface MapGroupDef {
  name: MapGroupName;
  color: string;
}

export const GROUPS: MapGroupDef[] = [
  { name: "People", color: "#e66f9b" },
  { name: "Work", color: "#3987e5" },
  { name: "Things", color: "#137a55" },
  { name: "Places", color: "#9a9284" },
];

const KIND_TO_GROUP: Record<string, MapGroupName> = {
  person: "People",
  people: "People",
  agent: "People",
  npc: "People",
  faction: "People",
  family: "People",
  contact: "People",
  pet: "People",
  project: "Work",
  concept: "Work",
  campaign: "Work",
  task: "Work",
  topic: "Work",
  event: "Work",
  hobby: "Work",
  goal: "Work",
  plan: "Work",
  service: "Things",
  device: "Things",
  account: "Things",
  plant: "Things",
  thing: "Things",
  item: "Things",
  tool: "Things",
  software: "Things",
  vehicle: "Things",
  food: "Things",
  recipe: "Things",
  organization: "Places",
  org: "Places",
  location: "Places",
  place: "Places",
  room: "Places",
  city: "Places",
  home: "Places",
  building: "Places",
  venue: "Places",
  business: "Places",
  school: "Places",
  store: "Places",
};

const ACCENT = "#ffb454";
const INK = "#f2e3d1";
const GOLDEN = Math.PI * (3 - Math.sqrt(5));
const MAX_ZOOM = 9;

export function groupOf(kind: string | null | undefined, explicit?: MapGroupName): MapGroupName {
  if (explicit && GROUPS.some((g) => g.name === explicit)) return explicit;
  if (!kind) return "Things";
  return KIND_TO_GROUP[kind.trim().toLowerCase()] ?? "Things";
}

/** World radius of a disc. Matches lib/graph/map.py disc_radius(). */
export function radius(facts: number): number {
  return 1.9 * Math.sqrt(Math.max(0, facts) + 1) + 1.5;
}

/** Where fact `place` of an entity sits, measured from the center of its disc. */
export function factSpot(place: number, facts: number): [number, number] {
  const r = (radius(facts) - 1.2) * Math.sqrt((place + 0.5) / Math.max(facts, 1));
  return [r * Math.cos(place * GOLDEN), r * Math.sin(place * GOLDEN)];
}

/** The fact under a point given from the center of the disc, or null. */
export function factAt(dx: number, dy: number, facts: number, reach: number): number | null {
  let best: number | null = null;
  let near = reach * reach;
  for (let i = 0; i < facts; i++) {
    const [x, y] = factSpot(i, facts);
    const d = (x - dx) ** 2 + (y - dy) ** 2;
    if (d < near) {
      near = d;
      best = i;
    }
  }
  return best;
}

export interface EngineNodeInput {
  id: number;
  name: string;
  kind: string;
  group?: MapGroupName;
  facts: number;
  x: number;
  y: number;
  radius?: number;
}

export interface EngineLinkInput {
  source: number;
  target: number;
  weight?: number;
}

export interface EngineData {
  nodes: EngineNodeInput[];
  links: EngineLinkInput[];
}

export interface EngineHoverEvent {
  entity: number;
  place: number | null;
  x: number;
  y: number;
}

export interface EngineCallbacks {
  select(id: number | null): void;
  fact(entityId: number, place: number): void;
  hover(ev: EngineHoverEvent | null): void;
}

export interface EngineLight {
  entities: [number, number][];
  facts: { entity: number | null; place: number | null; relevance: number }[];
  links: [number, number][];
}

export interface EngineInsets {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

export interface MapController {
  select(id: number | null, go?: boolean): void;
  mark(entity: number, place: number | null, go?: boolean): void;
  light(l: EngineLight | null): void;
  only(g: MapGroupName | null): void;
  fit(): void;
  zoom(by: number): void;
  setInsets(i: EngineInsets): void;
  destroy(): void;
}

interface InternalNode {
  id: number;
  name: string;
  group: MapGroupName;
  color: string;
  facts: number;
  x: number;
  y: number;
  r: number;
  near: number[];
  loose: boolean;
}

interface ViewState {
  x: number;
  y: number;
  k: number;
}

interface GoalState {
  from: ViewState;
  to: ViewState;
  t0: number;
  ms: number;
}

export function createMap(canvas: HTMLCanvasElement, data: EngineData, on: EngineCallbacks): MapController {
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return {
      select() {},
      mark() {},
      light() {},
      only() {},
      fit() {},
      zoom() {},
      setInsets() {},
      destroy() {},
    };
  }
  const c = ctx;
  const prefersReducedMotion =
    typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const colors = new Map(GROUPS.map((g) => [g.name, g.color]));

  const nodes: InternalNode[] = data.nodes
    .map((input) => {
      const group = groupOf(input.kind, input.group);
      return {
        id: input.id,
        name: input.name,
        group,
        color: colors.get(group) ?? "#137a55",
        facts: input.facts,
        x: input.x,
        y: input.y,
        r: input.radius ?? radius(input.facts),
        near: [],
        loose: true,
      };
    })
    .sort((a, b) => b.r - a.r);

  const byId = new Map(nodes.map((n) => [n.id, n]));
  const hasPath2D = typeof Path2D !== "undefined";

  const makeLines = (pairs: [number, number][]): Path2D | null => {
    if (!hasPath2D) return null;
    const p = new Path2D();
    for (const [a, b] of pairs) {
      const s = byId.get(a);
      const t = byId.get(b);
      if (s && t) {
        p.moveTo(s.x, s.y);
        p.lineTo(t.x, t.y);
      }
    }
    return p;
  };

  const edgePairs: [number, number][] = [];
  for (const lk of data.links) {
    const s = byId.get(lk.source);
    const t = byId.get(lk.target);
    if (s && t) {
      s.near.push(lk.target);
      t.near.push(lk.source);
      s.loose = false;
      t.loose = false;
      edgePairs.push([lk.source, lk.target]);
    }
  }
  const edgePath = makeLines(edgePairs);

  let W = 0;
  let H = 0;
  let dpr = 1;
  let inset: EngineInsets = { top: 0, right: 0, bottom: 0, left: 0 };
  let view: ViewState = { x: 0, y: 0, k: 0.2 };
  let goal: GoalState | null = null;
  let selected: InternalNode | null = null;
  let selPath: Path2D | null = null;
  let selNear = new Set<number>();
  let marked: { n: InternalNode; place: number } | null = null;
  let hovered: InternalNode | null = null;
  let group: MapGroupName | null = null;
  let lit: {
    ent: Map<number, number>;
    facts: Map<number, [number, number][]>;
    links: Path2D | null;
  } | null = null;
  let frame = 0;
  let touched = false;

  const ask = () => {
    if (!frame && typeof requestAnimationFrame === "function") frame = requestAnimationFrame(draw);
  };
  const middle = (): [number, number] => [(inset.left + W - inset.right) / 2, (inset.top + H - inset.bottom) / 2];
  const sx = (x: number) => (x - view.x) * view.k + middle()[0];
  const sy = (y: number) => (y - view.y) * view.k + middle()[1];
  const world = (px: number, py: number): [number, number] => [
    (px - middle()[0]) / view.k + view.x,
    (py - middle()[1]) / view.k + view.y,
  ];

  function frameOn(list: InternalNode[], most: number): ViewState {
    if (!list.length) return { x: 0, y: 0, k: 1 };
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const n of list) {
      x0 = Math.min(x0, n.x - n.r);
      x1 = Math.max(x1, n.x + n.r);
      y0 = Math.min(y0, n.y - n.r);
      y1 = Math.max(y1, n.y + n.r);
    }
    const w = Math.max(W - inset.left - inset.right - 48, 60);
    const h = Math.max(H - inset.top - inset.bottom - 48, 60);
    return {
      x: (x0 + x1) / 2,
      y: (y0 + y1) / 2,
      k: Math.min(w / Math.max(x1 - x0, 1), h / Math.max(y1 - y0, 1), most),
    };
  }

  function home(): ViewState {
    const connected = nodes.filter((n) => !n.loose);
    const pool = connected.length > 0 ? connected : nodes;
    return frameOn(pool.slice(0, W < 700 ? 70 : 260), 2);
  }

  function fly(to: ViewState) {
    if (prefersReducedMotion || !W) {
      view = to;
      goal = null;
    } else {
      goal = { from: { ...view }, to, t0: performance.now(), ms: 650 };
    }
    ask();
  }

  function disc(n: InternalNode, alpha: number) {
    const x = sx(n.x);
    const y = sy(n.y);
    const r = n.r * view.k;
    if (x + r < 0 || y + r < 0 || x - r > W || y - r > H) return;
    const gap = 3.35 * view.k;
    const dots = n.facts > 0 ? Math.min(Math.max((gap - 1.7) / 1.6, 0), 1) : 0;
    c.fillStyle = n.color;
    if (r < 0.9) {
      c.globalAlpha = alpha * 0.75;
      c.fillRect(x - 0.8, y - 0.8, 1.6, 1.6);
      return;
    }
    c.globalAlpha = alpha * (n.facts ? 0.85 - 0.71 * dots : 0.45);
    c.beginPath();
    c.arc(x, y, r, 0, Math.PI * 2);
    c.fill();
    if (!dots) return;
    const q = Math.min(gap * 0.3, 6);
    const steps = 5;
    for (let s = 0; s < steps; s++) {
      const a = Math.floor((n.facts * s) / steps);
      const b = Math.floor((n.facts * (s + 1)) / steps);
      c.globalAlpha = alpha * dots * (0.95 - s * 0.14);
      c.beginPath();
      for (let i = a; i < b; i++) {
        const [fx, fy] = factSpot(i, n.facts);
        const px = x + fx * view.k;
        const py = y + fy * view.k;
        if (px < -8 || py < -8 || px > W + 8 || py > H + 8) continue;
        if (q < 1.3) c.rect(px - q, py - q, q * 2, q * 2);
        else {
          c.moveTo(px + q, py);
          c.arc(px, py, q, 0, Math.PI * 2);
        }
      }
      c.fill();
    }
  }

  function drawLabel(n: InternalNode, boxes: [number, number, number, number][], alpha: number, force: boolean) {
    let x = sx(n.x);
    const y = sy(n.y);
    const r = n.r * view.k;
    if (x < -60 || x > W + 60 || y < -20 || y > H + 20) return;
    const size = Math.round(Math.min(Math.max(11, r * 0.32), 20));
    const fontFamily = typeof getComputedStyle === "function" ? getComputedStyle(canvas).fontFamily || "sans-serif" : "sans-serif";
    c.font = `${n === selected ? 600 : 500} ${size}px ${fontFamily}`;
    const text = n.name.length > 30 ? `${n.name.slice(0, 29)}…` : n.name;
    const w = c.measureText(text).width;
    if (x > 0 && x < W - inset.right) {
      x = Math.min(Math.max(x, w / 2 + 6), Math.max(w / 2 + 6, W - inset.right - w / 2 - 6));
    }
    const dotsOut = 3.35 * view.k > 1.7;
    const inside = w < r * 1.7 && !dotsOut;
    const ty = inside ? y : y + r + size * 0.75 + 2;
    const box: [number, number, number, number] = [x - w / 2 - 4, ty - size * 0.65, x + w / 2 + 4, ty + size * 0.65];
    if (!force && boxes.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) return;
    boxes.push(box);
    c.globalAlpha = alpha;
    c.textAlign = "center";
    c.textBaseline = "middle";
    c.lineJoin = "round";
    if (inside) {
      c.fillStyle = "#0f0d0c";
    } else {
      c.strokeStyle = "#0f0d0c";
      c.lineWidth = 3.5;
      c.strokeText(text, x, ty);
      c.fillStyle = INK;
    }
    c.fillText(text, x, ty);
  }

  function strokePath(p: Path2D | null, style: string, alpha: number, width: number) {
    if (!p) return;
    c.save();
    const [mx, my] = middle();
    c.translate(mx, my);
    c.scale(view.k, view.k);
    c.translate(-view.x, -view.y);
    c.strokeStyle = style;
    c.globalAlpha = alpha;
    c.lineWidth = width / view.k;
    c.stroke(p);
    c.restore();
  }

  function draw(now: number) {
    frame = 0;
    if (goal) {
      const t = Math.min((now - goal.t0) / goal.ms, 1);
      const e = t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2;
      const { from: a, to: b } = goal;
      view = { x: a.x + (b.x - a.x) * e, y: a.y + (b.y - a.y) * e, k: a.k * (b.k / a.k) ** e };
      if (t < 1) ask();
      else goal = null;
    }
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.globalAlpha = 1;
    c.clearRect(0, 0, W, H);
    const focus = !!(lit || selected || group);
    strokePath(edgePath, INK, focus ? 0.022 : 0.075, 1);
    if (selPath && !lit) strokePath(selPath, INK, 0.34, 1);
    if (lit) strokePath(lit.links, ACCENT, 0.5, 1.4);

    const strength = (n: InternalNode) => {
      if (n === selected) return 1;
      if (lit) return lit.ent.has(n.id) || lit.facts.has(n.id) ? 0.5 : 0.13;
      if (selected) return selNear.has(n.id) ? 0.85 : 0.13;
      if (group) return n.group === group ? 1 : 0.09;
      return n.loose ? 0.5 : 1;
    };
    for (let i = nodes.length - 1; i >= 0; i--) disc(nodes[i], strength(nodes[i]));

    if (lit) {
      for (const [id, rel] of lit.ent) {
        const n = byId.get(id);
        if (!n) continue;
        c.globalAlpha = 0.35 + 0.65 * rel;
        c.strokeStyle = ACCENT;
        c.lineWidth = 1.5;
        c.beginPath();
        c.arc(sx(n.x), sy(n.y), n.r * view.k + 3, 0, Math.PI * 2);
        c.stroke();
      }
      c.fillStyle = ACCENT;
      for (const [id, found] of lit.facts) {
        const n = byId.get(id);
        if (!n) continue;
        for (const [place, rel] of found) {
          const [fx, fy] = factSpot(place, n.facts);
          const x = sx(n.x + fx);
          const y = sy(n.y + fy);
          const q = Math.max(1.6 + 1.6 * rel, Math.min(view.k, 6) * 1.1);
          c.globalAlpha = 0.1 + 0.16 * rel;
          c.beginPath();
          c.arc(x, y, q * 3, 0, Math.PI * 2);
          c.fill();
          c.globalAlpha = 0.45 + 0.55 * rel;
          c.beginPath();
          c.arc(x, y, q, 0, Math.PI * 2);
          c.fill();
        }
      }
    }
    if (marked) {
      const [fx, fy] = factSpot(marked.place, marked.n.facts);
      c.globalAlpha = 1;
      c.strokeStyle = lit ? ACCENT : INK;
      c.lineWidth = 1.8;
      c.beginPath();
      c.arc(sx(marked.n.x + fx), sy(marked.n.y + fy), Math.max(6, view.k * 1.9), 0, Math.PI * 2);
      c.stroke();
    }

    const boxes: [number, number, number, number][] = [];
    if (selected) drawLabel(selected, boxes, 1, true);
    if (hovered && hovered !== selected) drawLabel(hovered, boxes, 1, true);
    if (lit) {
      for (const [id] of [...lit.ent].sort((a, b) => b[1] - a[1])) {
        const n = byId.get(id);
        if (n && n !== selected && n !== hovered) drawLabel(n, boxes, 1, false);
      }
    }
    let tried = 0;
    for (const n of nodes) {
      if (n === selected || n === hovered || lit?.ent.has(n.id)) continue;
      if (!lit && !(selected && selNear.has(n.id)) && !(group === n.group) && n.r * view.k < 3.5) continue;
      if (++tried > 700) break;
      const s = strength(n);
      if (s >= 0.4 && !(lit && s < 1 && !lit.facts.has(n.id))) drawLabel(n, boxes, 0.92, false);
    }
    c.globalAlpha = 1;
  }

  function hit(px: number, py: number, slack: number): InternalNode | null {
    const [x, y] = world(px, py);
    let best: InternalNode | null = null;
    let near = slack / view.k;
    for (const n of nodes) {
      const d = Math.hypot(n.x - x, n.y - y) - n.r;
      if (d < near) {
        near = d;
        best = n;
      }
    }
    return best;
  }

  const factUnder = (n: InternalNode, px: number, py: number): number | null => {
    if (3.35 * view.k < 5) return null;
    const [x, y] = world(px, py);
    return factAt(x - n.x, y - n.y, n.facts, Math.max(1.9, 9 / view.k));
  };

  function zoomAt(px: number, py: number, by: number) {
    goal = null;
    touched = true;
    const [x, y] = world(px, py);
    const k = Math.min(Math.max(view.k * by, Math.min(W, H) / 7000), MAX_ZOOM);
    view = { k, x: x - (px - middle()[0]) / k, y: y - (py - middle()[1]) / k };
    ask();
  }

  const fingers = new Map<number, [number, number]>();
  let moved = 0;
  const at = (e: PointerEvent | WheelEvent): [number, number] => {
    const b = canvas.getBoundingClientRect();
    return [e.clientX - b.left, e.clientY - b.top];
  };
  const down = (e: PointerEvent) => {
    canvas.setPointerCapture?.(e.pointerId);
    moved = fingers.size ? 99 : 0;
    fingers.set(e.pointerId, at(e));
    goal = null;
  };
  const move = (e: PointerEvent) => {
    const p = at(e);
    const old = fingers.get(e.pointerId);
    if (!old) {
      if (e.pointerType !== "mouse") return;
      const n = hit(p[0], p[1], 6);
      if (n !== hovered) {
        hovered = n;
        ask();
      }
      canvas.style.cursor = n ? "pointer" : "grab";
      on.hover(n ? { entity: n.id, place: factUnder(n, p[0], p[1]), x: p[0], y: p[1] } : null);
      return;
    }
    const others = [...fingers].filter(([id]) => id !== e.pointerId).map(([, q]) => q);
    if (others.length) {
      const o = others[0];
      const before = Math.hypot(old[0] - o[0], old[1] - o[1]);
      const after = Math.hypot(p[0] - o[0], p[1] - o[1]);
      zoomAt((p[0] + o[0]) / 2, (p[1] + o[1]) / 2, after / Math.max(before, 1));
      view.x -= (p[0] - old[0]) / 2 / view.k;
      view.y -= (p[1] - old[1]) / 2 / view.k;
    } else {
      moved += Math.hypot(p[0] - old[0], p[1] - old[1]);
      if (moved > 5) {
        touched = true;
        view.x -= (p[0] - old[0]) / view.k;
        view.y -= (p[1] - old[1]) / view.k;
        canvas.style.cursor = "grabbing";
      }
    }
    fingers.set(e.pointerId, p);
    ask();
  };
  const up = (e: PointerEvent) => {
    if (!fingers.delete(e.pointerId) || e.type === "pointercancel" || fingers.size || moved > 5) return;
    const p = at(e);
    const n = hit(p[0], p[1], e.pointerType === "mouse" ? 6 : 18);
    const place = n ? factUnder(n, p[0], p[1]) : null;
    if (n && place !== null) on.fact(n.id, place);
    else on.select(n?.id ?? null);
  };
  const leave = () => {
    if (hovered) {
      hovered = null;
      ask();
    }
    on.hover(null);
  };
  const wheel = (e: WheelEvent) => {
    e.preventDefault();
    const p = at(e);
    zoomAt(p[0], p[1], Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0016)));
  };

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
    W = b.width;
    H = b.height;
    dpr = Math.min(typeof devicePixelRatio === "number" ? devicePixelRatio : 1, 2);
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    if (!touched && !selected && !lit) {
      view = home();
      goal = null;
    }
    ask();
  };
  const watch = typeof ResizeObserver !== "undefined" ? new ResizeObserver(size) : null;
  watch?.observe(canvas);
  size();

  return {
    select(id, go = true) {
      selected = id === null ? null : byId.get(id) ?? null;
      if (marked && marked.n !== selected) marked = null;
      selNear = new Set(selected?.near);
      selPath = selected ? makeLines(selected.near.map((o) => [selected!.id, o])) : null;
      if (selected && go) fly(frameOn([selected], Math.min(Math.max(2.2, 60 / selected.r), 4)));
      ask();
    },
    mark(entity, place, go = false) {
      const n = byId.get(entity);
      marked = n && place !== null ? { n, place } : null;
      if (marked && go) {
        const [fx, fy] = factSpot(place!, marked.n.facts);
        fly({ x: marked.n.x + fx, y: marked.n.y + fy, k: Math.max(view.k, 3.2) });
      }
      ask();
    },
    light(l) {
      if (!l) {
        lit = null;
        ask();
        return;
      }
      const facts = new Map<number, [number, number][]>();
      for (const f of l.facts) {
        if (f.entity !== null && f.place !== null) {
          facts.set(f.entity, [...(facts.get(f.entity) ?? []), [f.place, f.relevance]]);
        }
      }
      lit = { ent: new Map(l.entities), facts, links: makeLines(l.links) };
      touched = true;
      const onNodes = [...(lit.ent.size ? lit.ent : facts).keys()]
        .map((i) => byId.get(i))
        .filter((n): n is InternalNode => !!n);
      if (onNodes.length) fly(frameOn(onNodes, 2.2));
      ask();
    },
    only(g) {
      group = g;
      ask();
    },
    fit() {
      touched = false;
      fly(home());
    },
    zoom(by) {
      const [mx, my] = middle();
      zoomAt(mx, my, by);
    },
    setInsets(i) {
      inset = i;
      if (!touched && !selected && !lit) view = home();
      ask();
    },
    destroy() {
      if (frame && typeof cancelAnimationFrame === "function") cancelAnimationFrame(frame);
      watch?.disconnect();
      canvas.removeEventListener("pointerdown", down);
      canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerup", up);
      canvas.removeEventListener("pointercancel", up);
      canvas.removeEventListener("pointerleave", leave);
      canvas.removeEventListener("wheel", wheel);
    },
  };
}
