// The approval page. Every text that is shown goes in as a text node, never as
// markup: names of folders, agents and reasons come from elsewhere.
"use strict";

const view = document.getElementById("view");
const foot = document.getElementById("foot");
const where = document.getElementById("where");

// A challenge lasts two minutes; one older than this is fetched again.
const FRESH_MS = 100 * 1000;
const POLL_MS = 3000;
// How long a call may take. A question about the state gets less.
const CALL_MS = 95 * 1000;
const POLL_CALL_MS = 8 * 1000;

let screen = 0; // counts screens, so that a late answer changes nothing

const SVG = "http://www.w3.org/2000/svg";
const ICONS = {
  check: "M5 12.5l4.5 4.5L19 7.5",
  alert: "M12 6.5v7M12 17.4v.1",
  dash: "M7 12h10",
  next: "M9.5 6l6 6-6 6",
};

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "value" || key === "checked" || key === "disabled") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

function icon(name) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(SVG, "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

const button = (text, onclick, props) => h("button", { type: "button", class: "btn", onclick, ...props }, text);
const main = (text, onclick, props) => button(text, onclick, { class: "btn main", ...props });
const help = (text) => h("p", { class: "help" }, text);

/** Puts a screen on the page and returns its number. */
function show(name, kids, buttons) {
  screen += 1;
  view.replaceChildren(...kids.flat(Infinity).filter(Boolean));
  view.dataset.screen = name;
  foot.hidden = !buttons;
  foot.replaceChildren(...(buttons ? [h("div", {}, buttons)] : []));
  const heading = view.querySelector("h1");
  if (heading) {
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
  }
  window.scrollTo(0, 0);
  return screen;
}

/** One call of the app. `status` 0 means that the Mac did not answer. */
async function call(path, body, limit = CALL_MS) {
  const options = { credentials: "same-origin", cache: "no-store" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), limit);
  options.signal = stop.signal;
  try {
    const response = await fetch(path, options);
    const data = await response.json().catch(() => ({}));
    return { status: response.status, ok: response.ok, data };
  } catch {
    return { status: 0, ok: false, data: {} };
  } finally {
    clearTimeout(timer);
  }
}

const NO_ANSWER = "The Mac does not answer. It may be busy or asleep.";

function toBytes(text) {
  const raw = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

function toText(buffer) {
  if (!buffer) return null;
  let raw = "";
  for (const byte of new Uint8Array(buffer)) raw += String.fromCharCode(byte);
  return btoa(raw).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

const credentialList = (list) => list.map((c) => ({ type: c.type, id: toBytes(c.id) }));

async function assertion(options) {
  const credential = await navigator.credentials.get({
    publicKey: {
      challenge: toBytes(options.challenge),
      rpId: options.rpId,
      userVerification: "required",
      allowCredentials: options.allowCredentials || [],
      timeout: 120000,
    },
  });
  return {
    credentialId: toText(credential.rawId),
    clientDataJSON: toText(credential.response.clientDataJSON),
    authenticatorData: toText(credential.response.authenticatorData),
    signature: toText(credential.response.signature),
    userHandle: toText(credential.response.userHandle),
  };
}

/* ---------- signing in ---------- */

// Fetched before the press: a browser may want the passkey sheet right after it.
let signInOptions = null;

async function freshSignIn() {
  if (signInOptions && Date.now() - signInOptions.at < FRESH_MS) return signInOptions;
  const reply = await call("/api/session/start", {});
  signInOptions = reply.ok ? { ...reply.data, at: Date.now() } : null;
  return signInOptions;
}

function start() {
  where.textContent = "on your Mac";
  const note = h("p", { class: "help", role: "status" });
  const go = main("Sign in with your passkey", async () => {
    go.disabled = true;
    note.textContent = "";
    if (!window.PublicKeyCredential) {
      note.textContent = "This browser cannot use passkeys here.";
      return;
    }
    const options = await freshSignIn();
    if (!options) {
      note.textContent = NO_ANSWER;
      go.disabled = false;
      return;
    }
    signInOptions = null; // a challenge works once
    let answer;
    try {
      answer = await assertion(options);
    } catch {
      noPasskey();
      return;
    }
    const reply = await call("/api/session/finish", answer);
    if (reply.ok) requests();
    else if (reply.status === 0) {
      note.textContent = NO_ANSWER;
      go.disabled = false;
      freshSignIn();
    } else noPasskey();
  });
  show("start", [h("div", { class: "start" }, go, note)]);
  freshSignIn();
}

function noPasskey() {
  show("nokey", [
    h("h1", {}, "This device has no passkey yet"),
    h("p", {}, "Only a device that you added in the Karakos app can open this request."),
    h("ol", { class: "how" },
      h("li", {}, "On the Mac, open Karakos in the menu bar. Over screen sharing works too."),
      h("li", {}, "Choose ", h("b", {}, "Answer from another device"), "."),
      h("li", {}, "Scan the code with this phone.")),
    help("You can also answer this request there, in the Karakos app."),
  ], [button("Try my passkey again", start)]);
}

/* ---------- adding this device ---------- */

function deviceGuess() {
  const agent = navigator.userAgent;
  for (const name of ["iPhone", "iPad", "Android", "Mac", "Windows"]) {
    if (agent.includes(name)) return name === "Android" ? "Android phone" : name === "Windows" ? "Windows computer" : name;
  }
  return "My device";
}

const DEAD_CODE = "This code no longer works. Make a new one in the Karakos app.";

async function add(code) {
  if (!code || !window.PublicKeyCredential) {
    show("add-bad", [h("h1", {}, "Add this device"),
      h("p", {}, code ? "This browser cannot use passkeys here." : "This link is not complete. Make a new code in the Karakos app.")]);
    return;
  }
  let options = null;
  const freshAdd = async () => {
    if (options && Date.now() - options.at < FRESH_MS) return { ok: true };
    const reply = await call("/api/add/start", { code });
    options = reply.ok ? { ...reply.data, at: Date.now() } : null;
    return reply;
  };
  const note = h("p", { class: "help", role: "status" });
  const name = h("input", { class: "input", id: "name", maxlength: "40", autocomplete: "off", value: deviceGuess() });
  const fail = (text) => { note.textContent = text; go.disabled = false; };
  const go = main("Add this device", async () => {
    go.disabled = true;
    note.textContent = "";
    const started = await freshAdd();
    if (!options) return fail(started.status === 0 ? NO_ANSWER : DEAD_CODE);
    const given = options;
    options = null; // a challenge works once
    let credential;
    try {
      credential = await navigator.credentials.create({
        publicKey: {
          challenge: toBytes(given.challenge),
          rp: given.rp,
          user: { ...given.user, id: toBytes(given.user.id) },
          pubKeyCredParams: given.pubKeyCredParams,
          authenticatorSelection: given.authenticatorSelection,
          attestation: given.attestation,
          excludeCredentials: credentialList(given.excludeCredentials),
          timeout: given.timeout,
        },
      });
    } catch (error) {
      return fail(error && error.name === "InvalidStateError"
        ? "This device is added already. Open the page again and sign in."
        : "No passkey was made. Nothing changed.");
    }
    const reply = await call("/api/add/finish", {
      name: name.value,
      clientDataJSON: toText(credential.response.clientDataJSON),
      attestationObject: toText(credential.response.attestationObject),
    });
    if (reply.ok) {
      history.replaceState(null, "", "/");
      show("added", [h("span", { class: "badge is-ok" }, icon("check")), h("h1", {}, "This device is added"),
        help("You can answer folder requests with it now.")], [main("Continue", start)]);
      return;
    }
    if (reply.data.error === "full") return fail("Ten devices are added already. Remove one in the Karakos app.");
    fail(reply.status === 0 ? NO_ANSWER : "This device was not added. Try again with a new code.");
  });
  show("add", [
    h("h1", {}, "Add this device"),
    h("p", {}, "This device gets a passkey for your Mac. After that you can answer folder requests from it."),
    h("div", { class: "field" }, h("label", { class: "label", for: "name" }, "Name of this device"), name),
    note,
  ], [go]);
  const current = screen;
  const reply = await freshAdd();
  if (current === screen && !options && reply.status !== 0) {
    note.textContent = DEAD_CODE;
    go.disabled = true;
  }
}

/* ---------- the requests ---------- */

const RUNNING = ["working", "restarting"];

async function requests() {
  const reply = await call("/api/requests");
  if (reply.status === 401) return start();
  if (!reply.ok) {
    show("away", [h("h1", {}, "No answer"), h("p", {}, NO_ANSWER)], [button("Try again", requests)]);
    return;
  }
  const { mac, requests: list, answer } = reply.data;
  where.textContent = `on ${mac}`;
  if (answer && RUNNING.includes(answer.phase)) return wait(answer);
  if (list.length === 0) {
    show("nothing", [h("h1", {}, "Nothing is waiting.")], [button("Look again", requests)]);
    return;
  }
  if (list.length === 1) return ask(newForm(list[0], false));
  show("list", [
    h("h1", {}, "Folder requests"),
    h("ul", { class: "asks" }, list.map((request) => h("li", {},
      h("button", { type: "button", onclick: () => ask(newForm(request, true)) },
        h("span", {}, `${request.agent} asks for ${request.folder || "a folder"}`), icon("next"))))),
  ]);
}

/** What the person chose for one request, and what was prepared for it. */
function newForm(request, several) {
  return { request, several, level: request.level, folder: null, prepared: null, note: null };
}

const reason = (request) => h("div", { class: "reason" },
  h("span", {}, `${request.agent} says`), h("p", {}, request.reason));

const inHome = (trail) => (trail.length ? `In ${trail.join(", ")}, in your home folder` : "In your home folder");

const LEVELS = {
  look: "Look only: it can read and copy the files, and cannot change them.",
  change: "Look and change: it can change the files.",
};

function folderRows(form) {
  const { request, folder } = form;
  const asked = request.folder ? `It asked for "${request.folder}".` : `${request.agent} does not know its name.`;
  return h("dl", { class: "what" }, h("div", {}, h("dt", {}, "Folder"), h("dd", {},
    h("span", {}, folder ? folder.name : "Not chosen yet"),
    folder ? h("small", {}, inHome(folder.trail)) : null,
    h("small", {}, asked),
    button(folder ? "Choose another" : "Choose folder", () => pick(form), { class: "btn small" }))));
}

/** Asks the app to check the choice and to give the challenge to sign. */
async function prepare(form) {
  form.prepared = null;
  if (!form.folder) return { ok: false };
  const level = form.level;
  const reply = await call(`/api/requests/${form.request.id}/prepare`, { folder: form.folder.token, level });
  if (reply.ok && level === form.level) form.prepared = { ...reply.data, at: Date.now() };
  return reply;
}

/** What a refusal of the app means for the screen. True when it was handled. */
function problem(form, reply) {
  const error = reply.data.error;
  if (reply.status === 401) start();
  else if (error === "conflict") conflicted(form, reply.data);
  else {
    if (reply.status === 404) form.folder = null;
    form.note = reply.status === 0 ? NO_ANSWER
      : error === "needs_mac" ? "macOS asks for this folder at the Mac first. Allow it there once, or choose another folder."
      : error === "refused" ? reply.data.text
      : error === "passkey" ? "That passkey check did not pass. Nothing changed."
      : error === "changed" || reply.status === 404 ? "The folder is not where it was. Choose it again."
      : "That did not work. Nothing changed.";
    return false;
  }
  return true;
}

function ask(form) {
  const { request } = form;
  const note = h("div", { class: "note is-bad", role: "status", hidden: true });
  const tell = (text) => {
    note.replaceChildren(icon("alert"), h("div", {}, h("p", {}, text || "")));
    note.hidden = !text;
  };
  const restart = h("p", { class: "help" });
  const levelHelp = h("p", { class: "help" });
  const warning = h("p", { class: "help warning" }, "This includes deleting.");
  const paint = () => {
    levelHelp.textContent = LEVELS[form.level];
    warning.hidden = form.level !== "change";
    restart.textContent = form.prepared && !form.prepared.restarts
      ? "This folder is shared already. Nothing restarts."
      : `${request.agent} stops for a restart after it finishes its current work, then carries on.`;
    allow.disabled = !form.prepared;
    tell(form.note);
  };
  const check = async () => {
    allow.disabled = true;
    const current = screen;
    const reply = await prepare(form);
    if (current !== screen || !form.folder) return;
    if (!reply.ok && problem(form, reply)) return;
    if (!form.folder) return ask(form);
    paint();
  };
  const seg = h("div", { class: "seg", role: "radiogroup", "aria-label": `${request.agent} may` },
    [["look", "Look only"], ["change", "Look and change"]].map(([value, text]) => h("label", {},
      h("input", { type: "radio", name: "level", value, checked: form.level === value,
        onchange: () => { form.level = value; form.note = null; form.prepared = null; paint(); check(); } }),
      text)));
  const refuse = button("Refuse", async () => {
    refuse.disabled = true;
    const reply = await call(`/api/requests/${request.id}/refuse`, {});
    if (reply.ok) return refused(request, form.folder ? form.folder.name : request.folder);
    if (!problem(form, reply)) { paint(); refuse.disabled = false; }
  });
  const allow = main("Allow with passkey", async () => {
    allow.disabled = true;
    form.note = null;
    tell(null);
    const current = screen;
    if (!form.prepared || Date.now() - form.prepared.at > FRESH_MS) {
      const reply = await prepare(form);
      if (current !== screen) return;
      if (!reply.ok) { if (!problem(form, reply)) paint(); return; }
    }
    const prepared = form.prepared;
    let signed;
    try {
      signed = await assertion({ ...prepared, allowCredentials: [{ type: "public-key", id: toBytes(prepared.credentialId) }] });
    } catch {
      form.note = "The passkey was not used. Nothing changed.";
      paint();
      return;
    }
    form.prepared = null; // used up, whatever comes back
    const reply = await call(`/api/requests/${request.id}/allow`, signed);
    if (reply.ok) {
      return wait({ request: request.id, agent: request.agent, folder: prepared.name, level: prepared.level, phase: "working" });
    }
    // Drawn again: the folder may have to be chosen anew, or prepared again.
    if (!problem(form, reply)) ask(form);
  });
  show("ask", [
    form.several ? h("button", { type: "button", class: "link", onclick: requests }, "‹ All requests") : null,
    h("h1", {}, `${request.agent} asks for a folder`),
    reason(request),
    folderRows(form),
    h("div", {}, h("span", { class: "label" }, `${request.agent} may`), seg, levelHelp, warning),
    restart,
    note,
  ], [refuse, allow]);
  paint();
  if (form.folder && !form.prepared) check();
}

/** Somebody else was quicker, or another change runs. */
async function conflicted(form, data) {
  if (data.at) return answered(data);
  const current = screen;
  const reply = await call("/api/requests");
  if (current !== screen) return;
  if (reply.ok && reply.data.requests.some((r) => r.id === form.request.id)) {
    form.note = "Karakos is changing the folders now. Try again in a moment.";
    ask(form);
  } else answered({});
}

function answered(data) {
  let text = "This request was answered or has ended. There is nothing left to do.";
  if (data.at) {
    const time = new Date(data.at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const level = data.allowed ? (data.answered_level === "change" ? ", look and change" : ", look only") : "";
    const who = data.by ? data.by : "Someone at the Mac";
    text = `${who} ${data.allowed ? "allowed" : "refused"} this at ${time}${level}. There is nothing left to do.`;
  }
  show("old", [h("span", { class: "badge is-ok" }, icon("check")), h("h1", {}, "Already answered"),
    h("p", { class: "lead" }, text)], [button("Done", requests)]);
}

function refused(request, folder) {
  show("no", [h("span", { class: "badge is-bad" }, icon("dash")), h("h1", {}, "You refused"),
    h("p", { class: "lead" }, `${request.agent} does not get ${folder || "the folder"}, and it has been told. Nothing on the computer changed.`)],
  [button("Done", requests)]);
}

/* ---------- choosing the folder ---------- */

async function pick(form, at, from) {
  const current = screen;
  const reply = await call(at ? `/api/folders?at=${encodeURIComponent(at)}` : "/api/folders");
  if (current !== screen) return;
  if (!reply.ok) {
    // Stay where the person is, and say why the folder does not open.
    form.note = null;
    if (problem(form, reply)) return;
    if (from) picker(form, from, null, form.note);
    else ask(form);
    form.note = null;
    return;
  }
  picker(form, reply.data, null, null);
}

function picker(form, listing, selected, message) {
  const { here, parent, trail, folders } = listing;
  const inside = here.home ? [] : [...trail, here.name];
  const choose = (folder, parents) => {
    form.folder = { token: folder.token, name: folder.name, trail: parents };
    form.prepared = null;
    form.note = null;
    ask(form);
  };
  const back = here.home
    ? h("button", { type: "button", class: "link", onclick: () => ask(form) }, "‹ Back")
    : h("button", { type: "button", class: "link", onclick: () => pick(form, parent, listing) },
      `‹ ${trail.length ? trail[trail.length - 1] : "Home folder"}`);
  const rows = h("ul", { class: "dirs" }, folders.map((folder) => {
    const on = selected && selected.token === folder.token;
    return h("li", { class: on ? "is-on" : null },
      h("button", { type: "button", class: "pick", "aria-pressed": on ? "true" : "false",
        onclick: () => {
          const top = window.scrollY;
          picker(form, listing, on ? null : folder, null);
          window.scrollTo(0, top);
        } },
      h("span", { class: "fold" }), h("span", { class: "name" }, folder.name),
      folder.shared ? h("small", {}, "Already shared") : null, on ? icon("check") : null),
      h("button", { type: "button", class: "open", "aria-label": `Open ${folder.name}`,
        onclick: () => pick(form, folder.token, listing) }, icon("next")));
  }));
  const target = selected || (here.home ? null : here);
  const use = main(target ? `Use ${target.name}` : "Choose a folder",
    () => choose(target, selected ? inside : trail), { disabled: !target });
  show("pick", [
    h("h1", {}, "Which folder?"),
    reason(form.request),
    message ? h("div", { class: "note is-bad", role: "status" }, icon("alert"), h("div", {}, h("p", {}, message))) : null,
    h("div", {}, h("div", { class: "crumb" }, back, h("strong", {}, here.name)), rows),
    folders.length ? null : help("There are no folders in this one."),
    help(`${form.request.agent} cannot see this list. It learns only the folder you allow.`),
  ], [button("Refuse", async () => {
    const reply = await call(`/api/requests/${form.request.id}/refuse`, {});
    if (reply.ok) return refused(form.request, form.request.folder);
    if (!problem(form, reply)) ask(form);
  }), use]);
}

/* ---------- while the folder is added ---------- */

function wait(answer) {
  const step = (state, text) => h("li", { class: `is-${state}` },
    h("span", { class: "dot" }, state === "done" ? icon("check") : state === "running" ? h("span", { class: "spin" }) : null),
    h("span", {}, text));
  const steps = h("ol", { class: "prog" });
  const away = h("p", { class: "help warning", role: "status" });
  let restarting = false;
  const paint = () => {
    steps.replaceChildren(
      restarting ? step("done", `${answer.agent} finished its current work`)
        : step("running", `Waiting until ${answer.agent} has finished its current work`),
      step(restarting ? "running" : "later", "Restarting the virtual machine"));
  };
  restarting = answer.phase === "restarting";
  paint();
  const may = answer.level === "change" ? "look at it and change it" : "look at it";
  const current = show("wait", [
    h("h1", {}, `Adding ${answer.folder || "the folder"}`),
    h("p", { class: "lead" }, `You allowed ${answer.agent} to ${may}. You can close this page.`),
    steps,
    help(`${answer.agent} does not answer until this is done. Messages wait for it.`),
    away,
  ]);
  const poll = async () => {
    const reply = await call("/api/requests", undefined, POLL_CALL_MS);
    if (current !== screen) return;
    if (reply.status === 401) return start();
    const now = reply.ok ? reply.data.answer : null;
    away.textContent = reply.ok ? "" : `${NO_ANSWER} This page keeps asking.`;
    if (reply.ok) {
      if (!now || now.request !== answer.request) return answered({});
      if (now.phase === "done") return allowed(now);
      if (now.phase === "failed") return failed(now, restarting, reply.data.requests);
      if (now.phase === "ended") return answered({});
      if (now.phase === "restarting" && !restarting) { restarting = true; paint(); }
    }
    setTimeout(poll, POLL_MS);
  };
  setTimeout(poll, POLL_MS);
}

function allowed(answer) {
  const access = answer.level === "change"
    ? `It can look at ${answer.folder} and change it, including deleting.`
    : `It can look at ${answer.folder} and cannot change it.`;
  show("ok", [
    h("span", { class: "badge is-ok" }, icon("check")),
    h("h1", {}, `${answer.agent} has the folder`),
    h("p", { class: "lead" }, `${access} It is going on with its work.`),
    h("dl", { class: "what" },
      h("div", {}, h("dt", {}, "Allowed by"), h("dd", {}, answer.by ? `${answer.by}, with its passkey` : "Someone at the Mac")),
      h("div", {}, h("dt", {}, "Undo"), h("dd", {}, "Dashboard, Shared folders"))),
  ], [main("Done", requests)]);
}

function failed(answer, restarted, list) {
  const request = list.find((r) => r.id === answer.request);
  const what = restarted
    ? `The virtual machine did not start with it, so Karakos started it without. ${answer.agent} is running as before.`
    : `Karakos could not add it. ${answer.agent} is running as before.`;
  show("fail", [
    h("h1", {}, request ? `${answer.agent} asks for a folder` : "Not added"),
    request ? reason(request) : null,
    h("div", { class: "note is-bad" }, icon("alert"), h("div", {}, h("strong", {}, "The folder was not added"), h("p", {}, what))),
  ], request ? [
    button("Refuse", async () => {
      const reply = await call(`/api/requests/${request.id}/refuse`, {});
      if (reply.ok) refused(request, answer.folder);
      else requests();
    }),
    main("Try again", () => ask(newForm(request, false))),
  ] : [button("Done", requests)]);
}

/* ---------- start ---------- */

if (location.pathname === "/add") {
  const code = location.hash.slice(1);
  // Not left in the address bar or the history.
  history.replaceState(null, "", "/add");
  add(code);
} else {
  start();
}
