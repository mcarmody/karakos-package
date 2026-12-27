import { get, onTrouble, post, saveAnswers, fieldErrors } from "./api.js";
import { h, icon, mark } from "./dom.js";
import { aside, sectionForm } from "./sections.js";
import { button, note, runCheck } from "./signin.js";
import {
  changed, has, isSecret, load, missing, optionalState, save, setInstall, STATE_TEXT, stateOf, store,
  subscribe, valueOf, visible, visit,
} from "./store.js";

const app = document.getElementById("app");
const main = h("main", { class: "stage", id: "page", tabindex: "-1" });
const rail = h("nav", { class: "rail", "aria-label": "Setup steps" });
const banner = h("div", { class: "banner", role: "alert", hidden: true });
let leave = null; // unsaved work on the current page
let finished = false;

const needed = () => store.schema.filter((x) => !x.optional);
const afterNeed = () => store.schema.filter((x) => x.id === "agents");
const extra = () => store.schema.filter((x) => x.optional && x.id !== "agents");
const services = () => extra().filter((x) => x.check);
const tuning = () => extra().filter((x) => !x.check);
const ready = (x) => ["done", "untested"].includes(stateOf(x));
const problems = () => store.schema.filter((x) => missing(x).length || (stateOf(x) === "fix" && !(x.check && store.checks[x.check] && !store.checks[x.check].ok)));
const route = () => location.hash.replace(/^#\/?/, "") || "start";
const go = (id) => { location.hash = `#/${id}`; };

/* ---------- rail ---------- */
function drawRail() {
  const at = route();
  const req = needed();
  const done = req.filter(ready).length;
  const installing = store.install === "running";
  const locked = installing || finished; // the list stays as a record, without links
  const lit = finished ? 6 : Math.round((done / Math.max(req.length, 1)) * 5);
  // The step you are on is never red for being unfinished.
  const item = (id, text, was, cls = "", state = locked ? "done" : id === at && was === "fix" && !Object.keys(store.errors).length ? "todo" : was) => h(locked ? "span" : "a", { href: locked ? null : `#/${id}`, class: `rail-item ${cls} is-${state}`, "aria-current": at === id ? "step" : null },
    h("span", { class: "dot", "aria-hidden": "true" }, state === "done" ? icon("check") : state === "fix" ? icon("alert") : null),
    h("span", { class: "rail-text" }, text),
    state === "off" || state === "none" ? null : h("span", { class: "sr" }, `, ${STATE_TEXT[state] || ""}`));
  const current = store.schema.find((x) => x.id === at);
  const where = { start: "Before you start", connect: "Connect more", review: "Review", install: "Installing", done: "Finished" }[at] || (current && current.title) || "";
  const wasOpen = rail.querySelector("details")?.open && rail.dataset.at === at;
  const links = h("div", { class: "rail-list" }, [
    req.map((x) => item(x.id, x.title, stateOf(x))),
    locked ? [...afterNeed(), ...extra()].filter((x) => stateOf(x) !== "off").map((x) => item(x.id, x.title, stateOf(x)))
      : [...afterNeed().map((x) => item(x.id, x.title, stateOf(x))),
        item("connect", "Connect more", store.visited.has("connect") ? "done" : "todo"),
        item("review", "Review and install", "todo")],
  ]);
  const small = h("details", { class: "rail-menu" }, h("summary", {}, h("span", {}, where), locked ? null : h("span", { class: "rail-all" }, "All steps", icon("down"))), links.cloneNode(true));
  small.open = Boolean(wasOpen);
  rail.dataset.at = at;
  rail.replaceChildren(h("div", { class: "brand" }, mark(lit, installing), h("div", {}, h("strong", {}, "Karakos"),
    h("span", {}, finished ? "Ready" : installing ? "Installing" : `${done} of ${req.length} needed steps done`))), links, small,
  h("p", { class: "rail-foot" }, locked ? "" : "What you enter is saved on this computer as you go. You can close this page and come back."));
}

/* ---------- page frame ---------- */
function page({ title, intro, body, side, foot, cls = "" }) {
  const h1 = h("h1", { tabindex: "-1" }, title);
  main.replaceChildren(...[
    h("div", { class: `sheet ${cls}` },
      h("header", { class: "head" }, h1, intro ? h("p", { class: "intro" }, intro) : null),
      h("div", { class: "cols" }, h("div", { class: "col" }, body), side === undefined ? null : h("aside", { class: "aside", "aria-label": "Example" }, side))),
    foot ? h("footer", { class: "foot" }, h("div", { class: "foot-in" }, foot)) : null].filter(Boolean));
  document.title = `${title} · Karakos setup`;
  window.scrollTo(0, 0);
  if (!first) h1.focus({ preventScroll: true });
  first = false;
}
let first = true;
const link = (id, text, cls = "btn quiet") => h("a", { href: `#/${id}`, class: cls }, text);

/* ---------- pages ---------- */
const sayQuote = (who, t, me) => h("div", { class: `say ${me ? "is-me" : ""}` }, h("span", { class: "say-who" }, who), h("p", {}, t));

function startPage() {
  const begun = store.schema.some((x) => !["todo", "off"].includes(stateOf(x)));
  const next = needed().find((x) => !ready(x));
  if (begun) {
    page({
      title: "Welcome back",
      intro: "Everything you entered is still here.",
      body: [h("ul", { class: "conns" }, needed().map((x) => connRow(x, stateOf(x) === "todo" ? "To do" : STATE_TEXT[stateOf(x)]))),
        h("div", { class: "acts" }, link(next ? next.id : "review", "Carry on", "btn main big"))],
    });
    return;
  }
  const facts = [
    ["It remembers", "What you tell it stays on this computer. You can look through all of it, and tell it to forget."],
    ["It shows its work", "You see each step in Discord while it works, and you can stop it."],
    ["It asks first", "It sees only the folders, mail and calendars that you connect. You choose what it may change."],
    ["It uses Claude", "It thinks with your own Claude plan. Your messages, and the files it reads, go to Anthropic, the maker of Claude."],
    ["Have ready", "A paid Claude plan and a Discord account, which is free. Mail, calendar and the rest can wait."],
  ];
  page({
    cls: "stagewide",
    title: "Meet your household assistant",
    body: [
      h("p", { class: "lead" }, "Karakos is a small team of AI agents that lives on your own computer. You write to it as you would to a person. It looks things up, keeps plans and lists, and carries on with long jobs while you do something else."),
      h("dl", { class: "facts" }, facts.map(([a, b]) => h("div", {}, h("dt", {}, a), h("dd", {}, b)))),
      h("div", { class: "acts" }, link(needed()[0].id, "Start", "btn main big")),
    ],
    side: h("div", { class: "aside-in" },
      h("h2", {}, "A normal evening"),
      h("div", { class: "talk" },
        sayQuote("You", "Nana Bea comes on Sunday. What can we cook that Iris can eat?", true),
        sayQuote("Hearth", "The lemon chicken from March: no nuts, and Nana Bea asked for the recipe. You have everything but the lemons."),
        sayQuote("You", "Put lemons on the list and remind me at 3.", true),
        sayQuote("Hearth", "Done. Lemons are on the list, and I will remind you on Sunday at 3 pm.")),
      h("p", { class: "cap" }, "An example. Your assistant gets its own name in a moment.")),
  });
}

function sectionPage(sec) {
  visit(sec.id);
  const req = needed();
  const i = req.indexOf(sec);
  const isAgents = sec.id === "agents";
  const back = isAgents ? req.at(-1).id : sec.optional ? "connect" : i ? req[i - 1].id : "start";
  const after = isAgents ? "connect" : sec.optional ? "connect" : i < req.length - 1 ? req[i + 1].id : "agents";
  const side = h("div", { class: "aside-slot" });
  const outcome = h("div", { class: "outcome" });
  let form;
  const drawSide = () => { const a = aside(sec, form.read); side.replaceChildren(...(a ? [a] : [])); side.parentElement?.classList.toggle("is-empty", !a); };

  async function saveAll() {
    const errs = await save(form.pending());
    form.settle();
    return errs;
  }
  // Google needs the client ID and secret saved before its page can open.
  const forGoogle = async () => {
    const errs = await saveAll().catch(() => null);
    if (!errs) return false;
    const lack = ["google_client_id", "google_client_secret"].filter((k) => !has(k) || errs[k]);
    if (!lack.length) return true;
    const only = {};
    for (const k of lack) only[k] = errs[k] || "Fill this in before you sign in.";
    form.show(only);
    return false;
  };
  form = sectionForm(sec, { onChange: () => { outcome.replaceChildren(); drawSide(); drawNext(); }, ready: forGoogle });
  leave = () => { const p = form.pending(); return Object.keys(p).length ? save(p).catch(() => {}) : null; };

  const used = () => { const gate = { mail: "mail_provider", calendar: "calendar_mode" }[sec.id]; return gate ? form.read(gate) !== "none" : Object.values(form.pending()).some(Boolean) || stateOf(sec) !== "off"; };
  const testing = () => sec.check && (!sec.optional || used());
  let keep = false;
  async function next() {
    let errs;
    try { errs = await saveAll(); } catch { return; }
    const real = !sec.optional || used();
    if (real && !form.show(errs)) return;
    if (testing() && !keep && !(store.checks[sec.check] && store.checks[sec.check].ok)) {
      outcome.replaceChildren(h("div", { class: "waiting", role: "status" }, h("span", { class: "spin", "aria-hidden": "true" }), h("p", {}, "Testing the connection…")));
      outcome.scrollIntoView({ block: "nearest" });
      const r = await runCheck(sec.check);
      if (!r) { outcome.replaceChildren(); return; }
      drawResult(r);
      if (!r.ok) { keep = false; return; }
      if (sec.optional) { drawNext(); return; } // let the good news be read; the button now says where it goes
    }
    leave = null;
    go(after);
  }
  function drawResult(r) {
    outcome.replaceChildren(note(r.ok ? "ok" : "bad", h("strong", {}, r.ok ? "It works" : "That did not connect"), h("p", {}, r.message),
      r.ok ? null : h("div", { class: "acts" }, h("button", { type: "button", class: "btn quiet", onclick: () => { keep = true; leave = null; go(after); } }, "Keep it anyway"))));
    outcome.scrollIntoView({ block: "nearest" });
  }
  const forward = h("span", {});
  function drawNext() {
    const tested = sec.check && store.checks[sec.check] && store.checks[sec.check].ok && !Object.keys(form.pending()).length;
    const text = (!sec.optional || isAgents) ? "Continue" : !used() ? "Back to Connect more" : testing() && !tested ? "Save and test" : "Done";
    if (forward.firstChild?.textContent !== text) forward.replaceChildren(button(text, next, "main"));
  }
  page({
    title: sec.title, intro: sec.intro, side,
    body: [h("form", { class: "form", novalidate: true, onsubmit: (e) => { e.preventDefault(); forward.firstChild.click(); } }, form.el, h("button", { type: "submit", hidden: true, tabindex: "-1", "aria-hidden": "true" })), outcome],
    foot: [link(back, "Back"), forward],
  });
  drawSide(); drawNext();
  if (sec.optional && store.checks[sec.check] && stateOf(sec) !== "off") drawResult(store.checks[sec.check]);
}

const WHY = {
  mail: "Read, draft or send, as you allow", calendar: "Google, iCloud, or a private link", home_assistant: "See and switch devices",
  alerts: "A push message when Discord is out of reach", github: "Read your repositories", limits: "The agents stop when they reach one",
};
function connRow(x, text) {
  const st = stateOf(x);
  return h("li", {}, h("a", { href: `#/${x.id}`, class: "conn" },
    h("span", { class: "conn-main" }, h("strong", {}, x.title), h("span", {}, WHY[x.id] || x.intro)),
    h("span", { class: `state is-${st}` }, st === "done" ? icon("check") : st === "fix" ? icon("alert") : null, text), icon("next")));
}
function connectPage() {
  visit("connect");
  const row = (x) => connRow(x, optionalState(x));
  page({
    title: "Connect more", intro: "All of these are optional, and you can come back to any of them later.",
    body: [h("h2", { class: "group" }, "Services"), h("ul", { class: "conns" }, services().map(row)),
      tuning().length ? [h("h2", { class: "group" }, "Settings"), h("ul", { class: "conns" }, tuning().map(row))] : null],
    foot: [link(afterNeed().length ? "agents" : needed().at(-1).id, "Back"), link("review", "Continue to review", "btn main")],
  });
}

function shown(f) {
  if (isSecret(f)) return store.saved.has(f.key) ? "Saved, hidden" : "";
  const v = store.values[f.key] ?? "";
  const val = v !== "" ? v : f.default;
  if (f.type === "bool") return val === "true" ? "On" : "Off";
  if (f.type === "choice") return (f.choices.find((c) => c.value === val) || {}).label || val;
  if (f.type === "snowflake" && store.names[val]) return store.names[val];
  if (f.type === "agents") {
    try {
      const list = JSON.parse(val || "[]");
      return Array.isArray(list) ? list.map((a) => `${a.name} (#${a.channel_name || String(a.name).toLowerCase()})`).join(", ") : "";
    } catch { return ""; }
  }
  if (f.type === "chips") return String(val || "").replace(/[|\n]/g, ", ");
  if (f.type === "money" && val) return `$${val}`;
  return String(val || "").replace(/[|\n]/g, ", ");
}
function reviewPage() {
  visit("review");
  const bad = problems();
  const soft = store.schema.filter((x) => !bad.includes(x) && ["fix", "untested"].includes(stateOf(x)));
  const block = (x) => {
    const st = stateOf(x);
    const rows = x.fields.filter((f) => visible(f) && f.key !== "google_refresh_token" && (shown(f) !== "" || missing(x).includes(f.key)) && !(f.advanced && (store.values[f.key] || f.default) === f.default));
    const std = x.fields.filter((f) => f.advanced && visible(f) && (store.values[f.key] || f.default) === f.default).length;
    return h("section", { class: "rev" }, h("div", { class: "rev-head" }, h("h2", {}, x.title),
      ["fix", "untested", "todo"].includes(st) ? h("span", { class: `state is-${st}` }, icon("alert"), STATE_TEXT[st]) : null, h("a", { href: `#/${x.id}`, class: "link" }, "Change", h("span", { class: "sr" }, ` ${x.title}`))),
    h("dl", {}, rows.map((f) => h("div", {}, h("dt", {}, f.label), h("dd", { class: missing(x).includes(f.key) ? "is-missing" : f.type === "snowflake" ? "num" : "" }, missing(x).includes(f.key) ? "Missing" : shown(f)))),
      std ? h("div", {}, h("dt", {}, "More settings"), h("dd", { class: "soft" }, `${std} left as they are`)) : null));
  };
  const off = extra().filter((x) => stateOf(x) === "off");
  const portSlot = h("div", { class: "port-box" });
  get("/api/ports").then((p) => {
    if (!portSlot.isConnected || !p || !p.taken) return;
    const inp = h("input", { class: "input num short", type: "text", inputmode: "numeric", value: String(p.dashboard_port || 3000), name: "dashboard_port" });
    inp.addEventListener("change", () => { save({ dashboard_port: inp.value.trim() }).catch(() => {}); });
    portSlot.replaceChildren(note("warn",
      h("strong", {}, `Port ${p.dashboard_port || 3000} is already in use`),
      h("p", {}, "Choose a different port for the dashboard."),
      h("div", { class: "control" }, inp)));
  }).catch(() => {});
  const err = h("div", { class: "outcome" });
  async function install() {
    err.replaceChildren();
    try {
      // One last full check on the server before anything is changed.
      const all = {};
      for (const x of store.schema) for (const f of x.fields) if (!isSecret(f) && visible(f) && store.values[f.key]) all[f.key] = store.values[f.key];
      const e = await saveAnswers(all);
      if (Object.keys(e).length) { Object.assign(store.errors, e); changed(); reviewPage(); return; }
      await post("/api/install");
      begin();
    } catch (e) {
      if (e.kind !== "refused") return;
      const fields = fieldErrors(e.body);
      Object.assign(store.errors, fields);
      err.replaceChildren(note("bad", h("strong", {}, "The installation did not start"), h("p", {}, e.message)));
    }
  }
  const go1 = bad.length ? link(bad[0].id, `Finish ${bad[0].title}`, "btn main") : button("Install Karakos", install, "main");
  page({
    title: bad.length ? "Almost there" : "Ready to install",
    intro: bad.length ? `${bad.map((x) => x.title).join(", ")}: something is still missing.` : "Check the list, then install. You can change all of this later.",
    body: [soft.length && !bad.length ? note("warn", h("strong", {}, "Not confirmed"), h("p", {}, `${soft.map((x) => x.title).join(", ")}: the last test did not pass or has not run. You can install anyway.`)) : null,
      store.schema.filter((x) => !off.includes(x)).map(block),
      off.length ? h("section", { class: "rev" }, h("div", { class: "rev-head" }, h("h2", {}, "Left out"), link("connect", "Add", "link")), h("p", { class: "help" }, off.map((x) => x.title).join(", "))) : null,
      portSlot, err],
    foot: [link("connect", "Back"), go1],
  });
}

/* ---------- install ---------- */
const run = { steps: [], stream: null, t0: 0, lost: false, trying: false, failed: null };
function begin() {
  Object.assign(run, { steps: [], t0: Date.now(), lost: false, failed: null });
  setInstall("running");
  if (route() === "install") installPage(); else go("install");
}
let shownResult = null;
async function tryResult() {
  if (run.trying || shownResult) return;
  run.trying = true;
  try {
    const res = await fetch("/api/install/result", { credentials: "same-origin", cache: "no-store" });
    const r = res.ok ? await res.json().catch(() => null) : null;
    if (r && r.dashboard_url) {
      shownResult = r;
    } else if (res.status === 410) shownResult = { gone: true };
    if (shownResult) { run.stream?.close(); finished = true; setInstall("done"); if (route() === "done") donePage(); else go("done"); }
  } catch { /* the stream says when the connection is lost */ } finally { run.trying = false; }
}
function listen(draw) {
  run.stream?.close();
  const es = new EventSource("/api/install/events");
  run.stream = es;
  let settle;
  es.onopen = () => { run.lost = false; draw(); };
  es.onmessage = (m) => {
    let e; try { e = JSON.parse(m.data); } catch { return; }
    clearTimeout(settle);
    // The same step reports again as it moves on, and a new connection may repeat old steps.
    const old = run.steps.find((x) => x.step === e.step);
    if (old) Object.assign(old, e); else run.steps.push({ ...e, at: Date.now() });
    const cur = run.steps.find((x) => x.step === e.step);
    if (e.text && cur.log?.at(-1) !== e.text) (cur.log ||= []).push(e.text);
    if (e.status !== "running") cur.end ||= Date.now();
    run.failed = e.status === "failed" ? cur : run.failed;
    if (e.status === "failed") { es.close(); setInstall("failed"); }
    else if (run.steps.every((x) => x.status === "done")) settle = setTimeout(tryResult, 1500);
    draw();
  };
  es.onerror = async () => {
    if (run.failed || shownResult) return;
    await tryResult();
    if (!shownResult) { run.lost = true; draw(); if (es.readyState === 2) setTimeout(() => { if (route() === "install" && !run.failed && !shownResult) listen(draw); }, 3000); }
  };
}
const clock = (ms) => { const t = Math.max(0, Math.round(ms / 1000)); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
function installPage() {
  if (!store.install) return go("review");
  if (finished) return go("done");
  const stepsEl = h("ol", { class: "prog" });
  const status = h("div", { class: "outcome" });
  const timer = h("span", { class: "num" });
  const logText = h("pre", {});
  const log = h("details", { class: "more" }, h("summary", {}, icon("next"), "Details"), logText);
  const foot = h("div", { class: "foot-in" });
  const seen = new Map();
  function draw() {
    for (const x of run.steps) {
      const key = `${x.status}|${x.text}`;
      let li = seen.get(x.step);
      if (li && li.dataset.key === key) continue;
      const fresh = h("li", { class: `is-${x.status}`, "data-key": key }, h("span", { class: "dot", "aria-hidden": "true" }, x.status === "done" ? icon("check") : x.status === "failed" ? icon("alert") : h("span", { class: "spin" })),
        h("span", {}, (x.status === "failed" && x.log && x.log[0]) || x.text || x.step, h("span", { class: "sr" }, { running: ", in progress", done: ", done", failed: ", failed" }[x.status])));
      if (li) li.replaceWith(fresh); else stepsEl.append(fresh);
      seen.set(x.step, fresh);
    }
    if (!run.steps.length && !run.failed) stepsEl.replaceChildren(h("li", { class: "is-running" }, h("span", { class: "dot" }, h("span", { class: "spin" })), h("span", {}, "Starting")));
    else stepsEl.querySelector("li:not([data-key])")?.remove();
    logText.textContent = run.steps.map((x) => (x.log || []).map((l) => `${x.step}: ${l}`).join("\n")).join("\n");
    if (run.failed) {
      main.querySelector("h1").textContent = "The installation stopped";
      main.querySelector(".intro").textContent = "Nothing you entered is lost.";
      status.replaceChildren(note("bad", h("strong", {}, run.failed.text || "One step failed."), h("p", {}, "Try again first: a slow or dropped connection is the usual cause. If it stops at the same place, copy the details and ask for help.")));
      foot.replaceChildren(link("review", "Change my answers"), h("div", { class: "acts" },
        button("Copy details", async (b) => { await copy(logText.textContent, b); }, "quiet"), button("Try again", async () => { try { await post("/api/install"); begin(); } catch (e) { if (e.kind === "refused") status.append(note("bad", e.message)); } }, "main")));
      foot.parentElement || main.append(h("footer", { class: "foot" }, foot));
    } else status.replaceChildren(...(run.lost ? [note("warn", h("strong", {}, "This page lost its connection"), h("p", {}, "The installation goes on without it. Trying again…"))] : []));
  }
  page({
    title: "Installing Karakos", intro: "This takes a while. Keep the computer awake; you can use it for other things.",
    body: [h("p", { class: "timer" }, "Time so far ", timer), stepsEl, status, log],
  });
  const tick = () => { if (!timer.isConnected) return clearInterval(t); if (!run.failed) timer.textContent = clock(Date.now() - (run.t0 ||= Date.now())); return undefined; };
  const t = setInterval(tick, 1000); tick(); draw();
  if (store.install === "failed" && !run.failed) setInstall("running");
  if (!run.failed) listen(draw);
  return undefined;
}

async function copy(text, b) {
  const was = b.dataset.was ||= b.textContent;
  try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch { b.textContent = "Select it and copy"; }
  setTimeout(() => { b.textContent = was; }, 2500);
}
function donePage() {
  if (!shownResult) { tryResult().then(() => { if (!shownResult) { shownResult = { gone: true }; donePage(); } }); return; }
  const r = shownResult;
  const name = valueOf("primary_agent_name") || valueOf("system_name") || "Your assistant";
  const side = h("div", { class: "aside-in" },
    h("h2", {}, "Try one of these"),
    h("ul", { class: "allow" }, [
      "What do you know about me?",
      "Plan three dinners without nuts.",
      "Every Sunday at 6, remind me to plan the week.",
      "Sort my recipes by season.",
    ].map((t) => h("li", { class: "is-on" }, h("span", {}, `“${t}”`)))));
  if (r.gone) {
    page({ title: `${name} is running`, intro: "The dashboard's address and password were shown once already, so they are not on this page any more.",
      body: [h("p", {}, "Open the dashboard from the Karakos icon in the menu bar or the taskbar. The user name is ", h("b", {}, "admin"), "."),
        h("p", {}, "Lost the password? It is kept inside the Karakos machine, in the file config/.env of the karakos folder, on the line DASHBOARD_PASSWORD.")],
      side });
    return;
  }
  let kept = false;
  let revealed = false;
  const pw = h("output", { class: "pw", id: "pw" }, r.dashboard_password || "");
  addEventListener("beforeunload", (e) => { if (!kept && r.dashboard_password) e.preventDefault(); });
  const greetingSlot = h("div", { class: "greeting-quote" });
  const introEl = h("p", { class: "intro" }, "Save the password now. This page shows it once.");
  const failures = Array.isArray(r.extra_agent_failures) ? r.extra_agent_failures : [];
  const open = h("a", { class: "btn big", href: r.dashboard_url, target: "_blank", rel: "noopener noreferrer" }, "Open the dashboard", icon("out"));
  const discordBtn = h("a", { class: "btn main big", href: "https://discord.com/app", target: "_blank", rel: "noopener noreferrer" }, "Answer in Discord", icon("out"));
  page({
    title: `${name} is running`,
    intro: "Save the password now. This page shows it once.",
    body: [
      failures.length ? note("warn", h("strong", {}, "Some extra agents were not finished"),
        h("p", {}, failures.join(" "))) : null,
      greetingSlot,
      h("div", { class: "acts" }, discordBtn, open),
      h("section", { class: "next" },
        h("h2", {}, "Sign-in for the dashboard"),
        h("p", { class: "help" }, "Save the password now. This page shows it once."),
        h("dl", { class: "keys" },
          h("div", {}, h("dt", {}, "Address"), h("dd", { class: "addr" }, r.dashboard_url), button("Copy", (b) => copy(r.dashboard_url, b), "quiet")),
          h("div", {}, h("dt", {}, "User name"), h("dd", { class: "addr" }, "admin"), button("Copy", (b) => copy("admin", b), "quiet")),
          h("div", {}, h("dt", {}, "Password"), h("dd", { class: "addr" }, pw), button("Show and copy", (b) => { kept = true; revealed = true; return copy(r.dashboard_password, b); }, "quiet")))),
      h("p", { class: "help" }, "Setup closes itself 10 minutes after the installation. The dashboard stays."),
    ],
    side,
  });

  // Poll for the first-boot greeting for up to 90 seconds.
  const deadline = Date.now() + 90000;
  let timer = null;
  const poll = async () => {
    if (!greetingSlot.isConnected) return;
    try {
      const data = await get("/api/greeting");
      if (data && data.greeting) {
        greetingSlot.replaceChildren(h("div", { class: "talk" }, sayQuote(name, data.greeting)));
        const headIntro = main.querySelector(".head .intro");
        if (headIntro) headIntro.textContent = "It has just written to you in Discord.";
        return;
      }
    } catch { /* server may have stopped or greeting not ready yet */ }
    if (Date.now() < deadline && greetingSlot.isConnected) {
      timer = setTimeout(poll, 3000);
    }
  };
  poll();
  void introEl; void revealed; void timer;
}

function sessionPage() {
  document.title = "Karakos setup";
  app.replaceChildren(h("main", { class: "notice", id: "page" }, h("img", { src: "mark.svg", alt: "", width: "72", height: "72" }), h("h1", {}, "Open setup from the Karakos app"),
    h("p", {}, "This page is not signed in. For safety, setup opens only from the app on this computer."),
    h("p", {}, "In the Karakos window, or its icon in the menu bar or the taskbar, choose Open setup. What you entered is still saved."),
      h("p", { class: "help" }, "Installed from a terminal? Run the setup-url command again and open the address it prints.")));
}

/* ---------- start ---------- */
let state = "ok", retry;
onTrouble((kind) => {
  if (kind === state || finished) return;
  state = kind;
  if (kind === "session") { banner.hidden = true; sessionPage(); return; }
  banner.hidden = kind !== "offline";
  clearInterval(retry);
  if (kind === "offline") {
    banner.replaceChildren(icon("alert"), h("span", {}, "Setup is not answering. Check that Karakos is still running. What you saved is safe; this page keeps trying."));
    retry = setInterval(() => { if (!document.hidden) get("/api/schema").catch(() => {}); }, 3000);
  }
});

function draw() {
  if (state === "session") return;
  const id = route();
  if (finished && id !== "done") { go("done"); return; }
  if (store.install === "running" && id !== "install" && !finished) { go("install"); return; }
  const sec = store.schema.find((x) => x.id === id);
  leave = null;
  if (sec) sectionPage(sec);
  else ({ connect: connectPage, review: reviewPage, install: installPage, done: donePage }[id] || startPage)();
  drawRail();
}
window.addEventListener("hashchange", async () => { const l = leave; if (l) await l(); draw(); });

async function boot() {
  try {
    await load();
  } catch (e) {
    if (e.kind === "session") return;
    app.replaceChildren(h("div", { class: "boot" }, h("p", {}, e.message), button("Try again", boot, "main")));
    return;
  }
  if (store.install === "done") finished = true;
  app.replaceChildren(banner, h("div", { class: "shell" }, rail, main));
  subscribe(drawRail);
  draw();
}
boot();
