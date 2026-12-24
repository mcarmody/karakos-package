// Small DOM helpers. No markup strings: every value goes in as text.
const SVG = "http://www.w3.org/2000/svg";

function apply(el, props) {
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value" || k === "checked" || k === "disabled") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
}

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  apply(el, props);
  el.append(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  return el;
}

export function s(tag, props, ...kids) {
  const el = document.createElementNS(SVG, tag);
  apply(el, props);
  el.append(...kids);
  return el;
}

const ICONS = {
  check: "M5 12.5l4.5 4.5L19 7.5",
  alert: "M12 6.5v7M12 17.4v.1",
  dash: "M7 12h10",
  out: "M9 6h9v9M18 6L7 17",
  next: "M9.5 6l6 6-6 6",
  down: "M6 9.5l6 6 6-6",
};
export function icon(name) {
  return s("svg", { class: "icon", viewBox: "0 0 24 24", "aria-hidden": "true" }, s("path", { d: ICONS[name] }));
}

const HALF = [
  "M135 610L457 530L510 615L162 710Z",
  "M60 967L552 685L604 770L112 1055Z",
  "M397 1092L644 838L698 922L467 1162Z",
];
const BRACE = "M278 72H705A154 154 0 0 1 859 226V238H760A60 60 0 0 0 705 178H460L552 332H859V435H495Z";
const FLIP = "translate(1826 0) scale(-1 1)";

// The Karakos mark. Its six rays are the progress meter: `lit` of them are on,
// and `busy` makes the next one breathe.
export function mark(lit = 6, busy = false) {
  const ray = (d, i, flip) => s("path", {
    d, transform: flip ? FLIP : null,
    class: `ray ${i < lit ? "is-lit" : ""} ${busy && i === lit ? "is-busy" : ""}`,
  });
  return s("svg", { class: "mark", viewBox: "40 50 1746 1134", "aria-hidden": "true" },
    s("path", { d: BRACE }), s("path", { d: BRACE, transform: FLIP }),
    s("path", { "fill-rule": "evenodd", d: "M546 515H1280L913 1116ZM728 616L913 922L1098 616Z" }),
    ...HALF.map((d, i) => ray(d, i, false)),
    ...HALF.map((d, i) => ray(d, 5 - i, true)));
}

export function outLink(href, text, cls = "link") {
  return h("a", { href, class: cls, target: "_blank", rel: "noopener noreferrer" }, text, icon("out"),
    h("span", { class: "sr" }, " (opens in a new tab)"));
}

let ids = 0;
export const uid = (p) => `${p}-${++ids}`;
