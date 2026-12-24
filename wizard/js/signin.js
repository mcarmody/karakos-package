// The three sign-in flows: Claude, Discord and Google.
import { get, post } from "./api.js";
import { h, icon, outLink } from "./dom.js";
import { has, nameIds, refresh, save, setCheck, store, subscribe, valueOf } from "./store.js";

export const note = (kind, ...kids) => h("div", { class: `note is-${kind}`, role: kind === "bad" ? "alert" : "status" },
  kind === "plain" ? null : icon(kind === "ok" ? "check" : "alert"), h("div", {}, ...kids));

export function button(text, onclick, cls = "") {
  const b = h("button", { type: "button", class: `btn ${cls}` }, text);
  b.addEventListener("click", async () => {
    if (b.getAttribute("aria-busy")) return;
    b.setAttribute("aria-busy", "true");
    try { await onclick(b); } finally { b.removeAttribute("aria-busy"); }
  });
  return b;
}

// Opened on the click itself, so the browser does not block it as a pop-up.
async function openAfter(work) {
  const tab = window.open("", "_blank");
  try {
    const url = await work();
    if (!/^https?:\/\//.test(url || "")) throw new Error("Setup did not return an address to open.");
    if (tab) { tab.opener = null; tab.location.href = url; }
    return url;
  } catch (e) { if (tab) tab.close(); throw e; }
}

// Calls fn every `ms` while `el` is on the page and the tab is in view.
export function poll(el, ms, fn) {
  const t = setInterval(async () => {
    if (!el.isConnected) return clearInterval(t);
    if (document.hidden) return undefined;
    if (await fn().catch(() => false)) clearInterval(t);
    return undefined;
  }, ms);
  return () => clearInterval(t);
}
const quiet = (p) => p.catch(() => null);

/* ---------- Claude ---------- */
const claudeDone = (s) => Boolean(s && (s.signed_in || s.connected || s.done || ["done", "ok", "connected", "signed_in", "complete"].includes(s.state || s.status)));

export function claudePanel(tokenView) {
  const root = h("div", { class: "panel", "data-key": "claude_oauth_token" });
  let url = "", failed = "", token = false;
  function draw() {
    if (has("claude_oauth_token")) {
      root.replaceChildren(h("div", { class: "row" }, h("span", { class: "badge is-ok" }, icon("check")),
        h("div", { class: "row-main" }, h("strong", {}, "Signed in to Claude"), h("p", { class: "help" }, "The sign-in is saved on this computer.")),
        button("Sign in again", start, "quiet")), ...(failed ? [note("bad", failed)] : []));
      if (url) root.append(codeStep());
      return;
    }
    root.replaceChildren(...[
      h("h2", {}, "Sign in to Claude"),
      h("p", { class: "help" }, "Karakos uses your own Claude plan. A tab opens at Claude; sign in there, and Claude shows you a code to paste back here."),
      failed ? note("bad", failed) : null,
      url ? codeStep() : h("div", { class: "acts" }, button("Sign in to Claude", start, "main")),
      token ? tokenView.el : h("button", { type: "button", class: "btn text", onclick: () => { token = true; draw(); tokenView.focus(); } }, "I already have a Claude token"),
    ].filter(Boolean));
  }
  function codeStep() {
    const input = h("input", { class: "input", id: "claude-code", autocomplete: "off", spellcheck: "false", autocapitalize: "none" });
    const send = button("Finish sign-in", async () => {
      const code = input.value.trim();
      if (!code) { input.focus(); return; }
      try {
        await post("/api/claude/code", { code });
        failed = "";
        for (let i = 0; i < 20; i++) {
          await refresh();
          if (has("claude_oauth_token")) break;
          const st = await quiet(get("/api/claude/status"));
          if (st && ["failed", "error"].includes(st.state || st.status)) throw new Error(st.message || "Claude did not accept that code.");
          if (claudeDone(st)) { await refresh(); store.saved.add("claude_oauth_token"); break; }
          await new Promise((r) => setTimeout(r, 500));
        }
        if (!has("claude_oauth_token")) throw new Error("Claude has not answered yet. Try the code once more, or start again.");
        url = "";
      } catch (e) { if (e.kind === "offline" || e.kind === "session") return; failed = e.message; url = e.status === 410 || e.status === 408 ? "" : url; }
      draw();
    }, "main");
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); send.click(); } });
    return h("div", { class: "code" },
      h("p", { class: "find" }, "Did no tab open? ", outLink(url, "Open the Claude sign-in page")),
      h("label", { class: "label", for: "claude-code" }, "Code from Claude"),
      h("div", { class: "joined-row" }, input, send),
      h("button", { type: "button", class: "btn text", onclick: () => { url = ""; failed = ""; draw(); } }, "Start again"));
  }
  async function start() {
    failed = "";
    try { url = await openAfter(async () => (await post("/api/claude/start")).url); } catch (e) { failed = e.message; }
    draw();
    root.querySelector("#claude-code")?.focus();
  }
  draw();
  const stop = subscribe(() => { if (!root.isConnected) stop(); else if (has("claude_oauth_token") && token) { token = false; draw(); } });
  return root;
}

/* ---------- Google ---------- */
export function googlePanel(ready) {
  const root = h("div", { class: "panel", "data-key": "google_refresh_token" });
  let waiting = "", failed = "";
  function draw() {
    const on = has("google_refresh_token");
    if (on && !waiting) {
      root.replaceChildren(h("div", { class: "row" }, h("span", { class: "badge is-ok" }, icon("check")),
        h("div", { class: "row-main" }, h("strong", {}, "Signed in with Google"), h("p", { class: "help" }, valueOf("calendar_write") === "true" ? "Karakos may see your calendar and add or remove events." : "Karakos may see your calendar and change nothing.")),
        button("Sign in again", start, "quiet")), ...(failed ? [note("bad", failed)] : []));
      return;
    }
    root.replaceChildren(...[
      h("h2", {}, "Sign in with Google"),
      h("p", { class: "help" }, "Google will say it has not verified this app. That is expected: the app is the one you just made. Choose Advanced, then the link that continues to it."),
      failed ? note("bad", failed) : null,
      waiting ? h("div", { class: "waiting" }, h("span", { class: "spin", "aria-hidden": "true" }), h("p", {}, "Waiting for Google. This page moves on by itself."), outLink(waiting, "Open the Google page")) : null,
      h("div", { class: "acts" }, button(waiting ? "Start again" : "Sign in with Google", start, waiting ? "quiet" : "main")),
    ].filter(Boolean));
  }
  async function start() {
    failed = "";
    if (!(await ready())) return;
    try {
      waiting = await openAfter(async () => {
        if (has("google_refresh_token")) await save({ google_refresh_token: "" });
        return (await post("/api/google/start")).url;
      });
      let left = 200;
      const halt = poll(root, 2000, async () => {
        await refresh();
        if (has("google_refresh_token")) { waiting = ""; failed = ""; delete store.errors.google_refresh_token; draw(); return true; }
        if (--left <= 0) { waiting = ""; failed = "Google did not answer. Sign in once more."; draw(); return true; }
        return false;
      });
      root.addEventListener("restart", halt, { once: true });
    } catch (e) { waiting = ""; failed = e.message; }
    draw();
  }
  draw();
  // The permission is part of the sign-in, so changing it needs a new one.
  root.again = async () => { if (!has("google_refresh_token")) return draw(); await quiet(save({ google_refresh_token: "" })); failed = "You changed what Karakos may do. Sign in again so Google knows."; return draw(); };
  return root;
}

/* ---------- Discord ---------- */
const CHANNELS = [
  ["channel_general", "Conversation", "Where you talk with your assistant.", "general", true],
  ["channel_signals", "Alerts", "Where it posts health checks and warnings.", "signals", true],
  ["channel_staff", "Agent notes", "Where the agents talk to each other. You can leave this out.", "staff-comms", false],
];
const list = (r, k) => (Array.isArray(r) ? r : (r && r[k]) || []);
const initials = (n) => (n || "?").trim().slice(0, 1).toUpperCase();

export function discordPanel(views) {
  const root = h("div", { class: "steps" });
  const d = { bot: null, botErr: "", guilds: null, channels: null, owner: undefined, notMe: false, err: "" };
  const guild = () => valueOf("discord_server_id");
  let picking = false;

  async function loadBot() {
    d.botErr = "";
    try {
      d.bot = await post("/api/discord/bot");
      if (d.bot.bot_id && valueOf("discord_bot_id") !== String(d.bot.bot_id)) await save({ discord_bot_id: String(d.bot.bot_id) });
      nameIds({ [d.bot.bot_id]: d.bot.name });
      await loadGuilds();
    } catch (e) { d.bot = null; d.botErr = e.message; }
    draw();
  }
  async function loadGuilds() {
    d.guilds = list(await quiet(get("/api/discord/guilds")), "guilds").map((g) => ({ ...g, id: String(g.id) }));
    nameIds(Object.fromEntries(d.guilds.map((g) => [g.id, g.name])));
    if (guild() && d.guilds.length && !d.guilds.some((g) => g.id === guild())) await save({ discord_server_id: "", channel_general: "", channel_signals: "", channel_staff: "", owner_discord_id: "" });
    if (!guild() && d.guilds.length === 1) await pickGuild(d.guilds[0].id);
    else if (guild() && !d.channels) await loadGuild();
  }
  async function pickGuild(id) {
    await save({ discord_server_id: id, channel_general: "", channel_signals: "", channel_staff: "", owner_discord_id: "" });
    d.channels = null; d.owner = undefined; d.notMe = false;
    await loadGuild();
  }
  async function loadGuild() {
    const q = encodeURIComponent(guild());
    const [ch, owner] = await Promise.all([quiet(get(`/api/discord/channels?guild=${q}`)), quiet(get(`/api/discord/owner?guild=${q}`))]);
    d.channels = ch ? list(ch, "channels").map((c) => ({ ...c, id: String(c.id) })) : null;
    d.err = ch ? "" : "Karakos could not read this server's channels. Check that the bot is still in it.";
    d.owner = owner && owner.id ? owner : null;
    nameIds(Object.fromEntries([...(d.channels || []).map((c) => [c.id, `#${c.name}`]), ...(d.owner ? [[d.owner.id, d.owner.name]] : [])]));
    const match = {};
    for (const [key, , , name] of CHANNELS) {
      const hit = d.channels && d.channels.find((c) => c.name === name);
      if (!valueOf(key) && hit) match[key] = hit.id;
    }
    if (Object.keys(match).length) await save(match);
  }

  const step = (n, title, state, ...body) => h("section", { class: `step is-${state}`, "aria-labelledby": `ds-${n}` },
    h("span", { class: "step-n", "aria-hidden": "true" }, state === "done" ? icon("check") : String(n)),
    h("div", { class: "step-body" }, h("h2", { id: `ds-${n}` }, title, state === "later" ? h("span", { class: "sr" }, " (after the step above)") : null), state === "later" ? null : body));

  function draw() {
    const hold = document.activeElement && root.contains(document.activeElement) ? document.activeElement.id : "";
    const tokenOk = Boolean(d.bot);
    const inServer = tokenOk && d.guilds && d.guilds.length > 0;
    const chOk = Boolean(valueOf("channel_general") && valueOf("channel_signals"));
    const intentOff = tokenOk && d.bot.message_content_intent === false;
    const s1 = step(1, "Make the bot", tokenOk && !intentOff ? "done" : "now",
      tokenOk ? h("div", { class: "row" }, avatar(d.bot), h("div", { class: "row-main" }, h("strong", {}, d.bot.name), h("p", { class: "help" }, "Your bot answered.")))
        : h("ol", { class: "how" },
          h("li", {}, outLink("https://discord.com/developers/applications", "Open the Discord developer page"), ". Sign in and choose New Application. Call it ", h("strong", {}, valueOf("system_name") || "Hearth"), "."),
          h("li", {}, "Open ", h("b", {}, "Bot"), " in the menu on the left. Turn on ", h("b", {}, "Message Content Intent"), " and save (2 in the drawing)."),
          h("li", {}, "On the same page choose ", h("b", {}, "Reset Token"), " (3 in the drawing), copy it, and paste it below. Discord shows it once.")),
      views.discord_bot_token.el,
      d.botErr ? note("bad", d.botErr) : null,
      d.botErr || (!tokenOk && has("discord_bot_token")) ? h("div", { class: "acts" }, button("Check the token again", loadBot)) : null,
      intentOff ? note("warn", h("strong", {}, "The bot cannot read messages yet."), h("p", {}, "On the bot's page in Discord, turn on Message Content Intent and choose Save Changes. Then check again."), h("div", { class: "acts" }, button("Check again", loadBot))) : null);
    const s2 = step(2, "Add it to your server", !tokenOk ? "later" : inServer ? "done" : "now",
      inServer
        ? h("div", { class: "field" }, d.guilds.length === 1
          ? h("div", { class: "row" }, h("strong", {}, d.guilds[0].name))
          : [h("label", { class: "label", for: "ds-guild" }, "Server"), h("select", { class: "input", id: "ds-guild", onchange: async (e) => { await pickGuild(e.target.value); draw(); } },
            guild() ? null : h("option", { value: "" }, "Choose a server"), d.guilds.map((g) => h("option", { value: g.id, selected: g.id === guild() }, g.name)))])
        : [h("p", {}, "Choose your server on the Discord page that opens, then Authorize. No server yet? In Discord, choose the + under your servers and make one; it is free."),
          h("div", { class: "acts" }, tokenOk && d.bot.invite_url ? outLink(d.bot.invite_url, `Add ${d.bot.name} to a server`, "btn main") : null, button("I have added it", async () => { await loadGuilds(); d.err = d.guilds.length ? d.err : "The bot is not in a server yet."; draw(); }, "quiet")),
          h("p", { class: "help" }, "This page notices by itself when the bot joins.")],
      d.err ? note("bad", d.err) : null);
    const s3 = step(3, "Choose the channels", !inServer || !guild() ? "later" : chOk ? "done" : "now",
      CHANNELS.map(([key, title, why, name, need]) => channelRow(key, title, why, name, need)));
    const owner = valueOf("owner_discord_id");
    const s4 = step(4, "Say who you are", !chOk || !guild() ? "later" : owner && !d.notMe ? "done" : "now",
      d.owner && !d.notMe
        ? h("div", { class: "row" }, h("span", { class: "avatar", "aria-hidden": "true" }, initials(d.owner.name)),
          h("div", { class: "row-main" }, h("strong", {}, d.owner.name), h("p", { class: "help" }, owner === String(d.owner.id) ? "That is you. Only you can give Karakos orders that stop or restart it." : "This person owns the server. Is this you?")),
          owner === String(d.owner.id) ? button("Not me", () => { d.notMe = true; draw(); }, "quiet")
            : h("div", { class: "acts" }, button("Yes, that is me", async () => { await save({ owner_discord_id: String(d.owner.id) }); draw(); }, "main"), button("No", () => { d.notMe = true; draw(); }, "quiet")))
        : [h("p", {}, "In Discord, open Settings, then Advanced, and turn on Developer Mode. Then right-click your own name in the server and choose Copy User ID."), views.owner_discord_id.el]);
    root.replaceChildren(s1, s2, s3, s4, byHand());
    if (hold) document.getElementById(hold)?.focus();
  }
  function avatar(bot) {
    const a = h("span", { class: "avatar", "aria-hidden": "true" }, initials(bot.name));
    if (/^https:\/\/cdn\.discordapp\.com\//.test(bot.avatar_url || "")) {
      const img = h("img", { src: bot.avatar_url, alt: "", width: "44", height: "44" });
      img.addEventListener("load", () => a.replaceChildren(img));
    }
    return a;
  }
  function channelRow(key, title, why, name, need) {
    const all = d.channels || [];
    const id = `ds-${key}`;
    const there = all.some((c) => c.name === name);
    const errId = `${id}-err`;
    return h("div", { class: "field channel", "data-key": key },
      h("label", { class: "label", for: id }, title, need ? null : h("span", { class: "opt" }, " optional")), h("p", { class: "help" }, why),
      h("div", { class: "joined-row" },
        h("select", { class: "input", id, "aria-describedby": errId, onchange: async (e) => { await save({ [key]: e.target.value }); draw(); } },
          h("option", { value: "" }, need ? "Choose a channel" : "None"),
          all.map((c) => h("option", { value: c.id, selected: c.id === valueOf(key) }, `#${c.name}`))),
        there || valueOf(key) ? null : button(`Create #${name}`, async () => {
          try {
            const c = await post("/api/discord/channels", { guild: guild(), name });
            const made = c.channel || c;
            d.channels = [...all, { id: String(made.id), name: made.name || name }];
            nameIds({ [made.id]: `#${made.name || name}` });
            await save({ [key]: String(made.id) });
            d.err = "";
          } catch (e) { d.err = e.message; }
          draw();
        })),
      h("p", { class: "err", id: errId, hidden: !store.errors[key] }, store.errors[key] || ""));
  }
  let open = false;
  function byHand() {
    const det = h("details", { class: "more", ontoggle: () => { open = det.open; } }, h("summary", {}, icon("next"), "Type the Discord IDs myself"));
    if (open) det.open = true;
    const box = h("div", { class: "more-body" });
    det.addEventListener("toggle", fill);
    function fill() {
      if (!det.open || box.childElementCount) return;
      box.append(...["discord_bot_id", "discord_server_id", ...CHANNELS.map((c) => c[0])].map((k) => views[`${k}!`]().el));
    }
    if (open) fill();
    det.append(box);
    return det;
  }

  root.tokenChanged = () => { d.bot = null; d.guilds = null; d.channels = null; return loadBot(); };
  draw();
  if (has("discord_bot_token")) loadBot();
  setTimeout(() => poll(root, 4000, async () => {
    if (!d.bot || picking || (d.guilds && d.guilds.length)) return false;
    picking = true;
    try { await loadGuilds(); if (d.guilds && d.guilds.length) { d.err = ""; draw(); } } finally { picking = false; }
    return false;
  }), 0);
  return root;
}

export async function runCheck(name) {
  try {
    const r = await post(`/api/check/${name}`);
    const out = { ok: true, message: r.message || "Connected." };
    setCheck(name, out);
    return out;
  } catch (e) {
    if (e.kind !== "refused") return null;
    const out = { ok: false, message: e.message };
    setCheck(name, out);
    return out;
  }
}
