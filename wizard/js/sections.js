// How each section is laid out, and the example beside it. A section or field
// that is not named here still appears, drawn from the schema alone.
import { h, icon, outLink } from "./dom.js";
import { fieldView, localZone, needText } from "./fields.js";
import { claudePanel, discordPanel, googlePanel, note } from "./signin.js";
import { has, missing, save, store, valueOf, visible } from "./store.js";

const APP_PASSWORD = {
  gmail: ["https://myaccount.google.com/apppasswords", "Google gives apps a separate password. Make one called Karakos and paste it here. Your account needs 2-Step Verification first."],
  icloud: ["https://account.apple.com/account/manage", "Sign in to your Apple account, choose App-Specific Passwords, and make one called Karakos."],
  fastmail: ["https://app.fastmail.com/settings/security", "In Fastmail, open Privacy & Security and make an app password with mail access."],
  yahoo: ["https://login.yahoo.com/account/security", "In Yahoo, open Account security and choose Generate app password."],
};

const quote = (who, text, me) => h("div", { class: `say ${me ? "is-me" : ""}` }, h("span", { class: "say-who" }, who), h("p", {}, text));
const allow = (title, rows) => [h("h2", {}, title), h("ul", { class: "allow" }, rows.map(([on, text]) =>
  h("li", { class: on ? "is-on" : "" }, icon(on ? "check" : "dash"), h("span", {}, text, h("span", { class: "sr" }, on ? " (yes)" : " (no)")))))];
const money = (n) => n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: n % 1 ? 2 : 0 });

const VOICE_SAMPLES = {
  plain: "Dentist 9:30. Recital 4:00. Buy flowers before.",
  warm: "A bit, but it fits. Dentist at 9:30, then nothing until Iris's recital at 4. You wanted to pick up flowers for that.",
  dry: "Two things. Dentist at 9:30, Iris's recital at 4. Consider flowers, unless you enjoy explaining yourself.",
  formal: "You have two appointments tomorrow: the dentist at 9:30 AM and Iris's recital at 4:00 PM. You noted that you would like to pick up flowers beforehand.",
};

const ASIDE = {
  about: () => [
    h("h2", {}, "What it does with this"),
    h("p", {}, "It starts out knowing it, so your first conversation is not an interview."),
    h("p", {}, "It is saved as plain text on this computer. Tell your assistant when something changes, and it corrects its notes."),
  ],
  assistant(v) {
    const sys = v("system_name") || "Hearth";
    const me = v("owner_name") || "Maya";
    const voice = v("assistant_voice") || "warm";
    return [
      h("h2", {}, "How it will sound"),
      h("div", { class: "talk" },
        quote(me, "Is tomorrow busy?", true),
        quote(sys, VOICE_SAMPLES[voice] || VOICE_SAMPLES.warm)),
      h("p", { class: "cap" }, "An example in the voice you choose. You can change it at any time: just tell it."),
    ];
  },
  basics(v) {
    const zone = v("timezone") || localZone();
    let now = "";
    try { now = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", timeZone: zone }).format(new Date()); } catch { /* not a time zone yet */ }
    const sys = v("system_name") || "Hearth", me = v("owner_name") || "Maya", place = v("location");
    return [h("h2", {}, "How it will sound"),
      quote(me, `${sys}, what time is it?`, true),
      quote(sys, now ? `It is ${now}${place ? ` in ${place.split(",")[0]}` : ""}, ${me}.` : "I do not know that time zone yet.")];
  },
  claude: () => allow("Your sign-in", [[true, "Stays on this computer"], [true, "Uses the Claude plan you already have"], [true, "Needs no separate key and brings no second bill"]]),
  discord: () => [h("h2", {}, "The page you are looking for"), portal()],
  agents: () => [
    h("h2", {}, "One or several?"),
    h("p", {}, "One assistant can do all of this. A second agent helps when a job has its own channel, its own memory of what was said, or its own way of talking."),
    h("p", {}, "Every agent uses your Claude plan. More agents use more of it."),
  ],
  limits(v) {
    const day = Number(v("cost_daily_limit")), month = Number(v("cost_monthly_limit"));
    if (!(day > 0) || !(month > 0)) return null;
    const days = Math.floor(month / day);
    const text = day > month ? "The daily limit is higher than the monthly one. Lower it, or raise the month."
      : days >= 31 ? `Even at ${money(day)} every day, a month stays under ${money(month)}.`
        : `At ${money(day)} every day, the ${money(month)} month is used up on day ${days}. Then the agents stop until the next month.`;
    const cells = Array.from({ length: 31 }, (_, i) => h("i", { class: i < days ? "is-on" : "" }));
    return [h("h2", {}, "What these limits mean"), h("div", { class: "month", "aria-hidden": "true" }, cells), h("p", {}, text)];
  },
  mail(v) {
    if (v("mail_provider") === "none") return null;
    const m = v("mail_mode");
    return allow("With these choices, Karakos has tools to", [[true, "read and search your mail"], [m !== "read", "write drafts for you to send"], [m === "send", "send mail in your name"]]);
  },
  calendar(v) {
    const m = v("calendar_mode");
    if (m === "none") return null;
    return allow("With these choices, Karakos has tools to", [[true, "see your events"], [m !== "link" && v("calendar_write") === "true", "add and remove events"]]);
  },
  home_assistant: (v) => allow("With these choices, Karakos has tools to", [[true, "see lights, sensors and rooms"], [v("ha_control") === "true", "switch devices on and off"], [false, "work locks, alarms, garage doors or covers (never)"]]),
  alerts: (v) => [h("h2", {}, "When it writes"), h("p", {}, `When Karakos has lost Discord for ${v("outage_alert_after_s") || 300} seconds, and once more when it is back. The message goes around Discord, so it still reaches you.`),
    h("p", {}, "It cannot write when this computer is off.")],
  github: () => allow("With these choices, Karakos has tools to", [[true, "read the repositories you list"], [false, "change anything in them"]]),
  network(v) {
    return [h("h2", {}, "Where the dashboard will be"), h("p", { class: "addr" }, `http://127.0.0.1:${v("dashboard_port") || 3000}`),
      h("p", {}, v("dashboard_lan") === "true" ? "Other devices in your home can open it too, at this computer's own address. It asks for the password." : "Only this computer can open it.")];
  },
};

// A drawing of Discord's Bot page: the two places the guide sends people to.
function portal() {
  return h("div", { class: "portal", role: "img", "aria-label": "Drawing of the Bot page on the Discord developer site, with the Reset Token button marked 3 and the Message Content Intent switch marked 2" },
    h("div", { class: "portal-nav" }, ["General Information", "Installation", "OAuth2", "Bot"].map((t) => h("span", { class: t === "Bot" ? "is-on" : "" }, t))),
    h("div", { class: "portal-page" },
      h("b", {}, "Token"), h("span", { class: "portal-btn" }, "Reset Token"), h("em", {}, "3"),
      h("b", {}, "Message Content Intent"), h("span", { class: "portal-switch" }), h("em", {}, "2")));
}

export function aside(sec, read) {
  const fn = ASIDE[sec.id];
  const kids = fn && fn(read);
  return kids ? h("div", { class: "aside-in" }, kids) : null;
}

function slugifyAgent(name) {
  const raw = String(name || "").trim().toLowerCase();
  if (!raw) return "";
  let slug = raw.replace(/[^a-z0-9-]+/g, "-").replace(/-+/g, "-").replace(/^-+|-+$/g, "");
  if (!slug || !/^[a-z]/.test(slug)) return "";
  slug = slug.slice(0, 32).replace(/-+$/g, "");
  return /^[a-z][a-z0-9-]*$/.test(slug) ? slug : "";
}

function parseExtraAgents(raw) {
  if (!raw) return [];
  try {
    const data = typeof raw === "string" ? JSON.parse(raw) : raw;
    return Array.isArray(data) ? data : [];
  } catch { return []; }
}

function zoneDisplayName(zone) {
  if (!zone) return "Unknown";
  try {
    const parts = new Intl.DateTimeFormat("en-US", { timeZone: zone, timeZoneName: "longGeneric" }).formatToParts(new Date());
    return parts.find((p) => p.type === "timeZoneName")?.value || zone;
  } catch { return zone; }
}

function agentsPanel(views, onChange) {
  const mainName = valueOf("system_name") || "Hearth";
  const mainInitial = mainName[0].toUpperCase();
  const listEl = h("div", {});
  const editorWrap = h("div", { class: "editor" });
  let editingIdx = -1;
  let editorOpen = false;

  const getAgents = () => parseExtraAgents(store.values.extra_agents || "");
  const persist = async (agents) => {
    const val = agents.length ? JSON.stringify(agents) : "";
    store.values.extra_agents = val;
    await save({ extra_agents: val });
    onChange();
    draw();
  };

  const nameInput = h("input", { class: "input", type: "text", name: "new_agent_name", placeholder: "Ledger", autocomplete: "off" });
  const jobInput = h("textarea", { class: "input", name: "new_agent_job", rows: 3, placeholder: "Keep the bakery's books. Every Friday, list the invoices that are not paid yet." });
  const voiceSelect = h("select", { class: "input", name: "new_agent_voice" },
    h("option", { value: "" }, `Like ${mainName}`),
    h("option", { value: "plain" }, "Plain"),
    h("option", { value: "warm" }, "Warm"),
    h("option", { value: "dry" }, "Dry"),
    h("option", { value: "formal" }, "Formal"));
  const channelSelect = h("select", { class: "input", name: "new_agent_channel" },
    h("option", { value: "" }, "New channel"));
  const edErr = h("p", { class: "err", role: "alert", hidden: true });
  const edTitle = h("h2", {}, "New agent");
  const addBtn = h("button", { type: "button", class: "btn main" }, "Add agent");

  const updateChannelHint = () => {
    const slug = slugifyAgent(nameInput.value) || "agent";
    channelSelect.firstChild.textContent = `New channel #${slug}`;
    addBtn.textContent = editingIdx >= 0 ? "Save changes" : nameInput.value.trim() ? `Add ${nameInput.value.trim()}` : "Add agent";
  };
  nameInput.addEventListener("input", () => { edErr.hidden = true; updateChannelHint(); });
  jobInput.addEventListener("input", () => { edErr.hidden = true; });

  const openEditor = (idx = -1) => {
    editingIdx = idx;
    editorOpen = true;
    edErr.hidden = true;
    if (idx >= 0) {
      const a = getAgents()[idx];
      edTitle.textContent = `Edit ${a.name}`;
      nameInput.value = a.name || "";
      jobInput.value = a.job || "";
      voiceSelect.value = a.voice || "";
    } else {
      edTitle.textContent = "New agent";
      nameInput.value = "";
      jobInput.value = "";
      voiceSelect.value = "";
    }
    updateChannelHint();
    draw();
    nameInput.focus();
  };

  addBtn.addEventListener("click", async () => {
    const name = nameInput.value.trim();
    const job = jobInput.value.trim();
    const voice = voiceSelect.value;
    const slug = slugifyAgent(name);
    const reserved = new Set([slugifyAgent(mainName), "monitor", "relay", "scheduler", "mcp-tools", "server"]);
    const agents = getAgents();
    if (!slug) { edErr.textContent = "Use letters or digits in the agent name."; edErr.hidden = false; nameInput.focus(); return; }
    if (reserved.has(slug)) { edErr.textContent = "That name is already used. Choose another."; edErr.hidden = false; nameInput.focus(); return; }
    if (agents.some((a, i) => i !== editingIdx && slugifyAgent(a.name) === slug)) { edErr.textContent = "That agent name is already used. Choose another."; edErr.hidden = false; nameInput.focus(); return; }
    if (!job) { edErr.textContent = "Describe what this agent should do."; edErr.hidden = false; jobInput.focus(); return; }
    const entry = { name, job, voice, channel_name: slug };
    if (editingIdx >= 0) agents[editingIdx] = entry;
    else agents.push(entry);
    editorOpen = false;
    editingIdx = -1;
    await persist(agents);
  });

  const cancelBtn = h("button", { type: "button", class: "btn quiet", onclick: () => { editorOpen = false; editingIdx = -1; draw(); } }, "Cancel");
  editorWrap.append(
    edTitle,
    h("div", { class: "field" }, h("label", { class: "label" }, "Name"), h("div", { class: "control" }, nameInput)),
    h("div", { class: "field" }, h("label", { class: "label" }, "What is its job?"), h("p", { class: "help" }, "Write it as you would tell a person. This becomes its instructions."), h("div", { class: "control" }, jobInput)),
    h("div", { class: "field" }, h("label", { class: "label" }, "How should it talk?"), h("div", { class: "control" }, voiceSelect)),
    h("div", { class: "field" }, h("label", { class: "label" }, "Where you talk with it"), h("p", { class: "help" }, "It answers everything in its own channel."), h("div", { class: "control" }, channelSelect)),
    edErr,
    h("div", { class: "acts" }, cancelBtn, addBtn));

  const addTrigger = h("div", { class: "acts" }, h("button", { type: "button", class: "btn quiet", onclick: () => openEditor(-1) }, "Add another agent"));

  const mkRow = (avatar, name, desc, right, isFirst = false) =>
    h("div", { class: "agent" },
      h("span", { class: `avatar ${isFirst ? "is-first" : ""}`, "aria-hidden": "true" }, avatar),
      h("div", {}, h("strong", {}, name), h("p", { class: "help" }, desc)),
      right);

  const builderToggle = views.builder_enabled?.el.querySelector("input");
  const reviewerToggle = views.reviewer_enabled?.el.querySelector("input");
  const switchFor = (input, label) => h("label", { class: "switch" }, input || h("input", { type: "checkbox", "aria-label": label }), h("span", { class: "track", "aria-hidden": "true" }));

  function draw() {
    const extras = getAgents();
    const rows = [
      mkRow(mainInitial, mainName, "Talks with you, does the work, and hands jobs to the others.", h("span", { class: "always" }, "Always on"), true),
      mkRow("M", "Monitor", "Watches that everything runs, and warns you.", h("span", { class: "always" }, "Always on")),
      mkRow("B", "Builder", "Writes and changes code when you ask for it.", switchFor(builderToggle, "Builder")),
      mkRow("R", "Reviewer", "Checks what the builder made.", switchFor(reviewerToggle, "Reviewer")),
      ...extras.map((a, idx) => mkRow(
        (a.name || "A")[0].toUpperCase(),
        a.name,
        `${a.job} In #${slugifyAgent(a.name)}.`,
        h("div", { class: "agent-actions" },
          h("button", { type: "button", class: "text-btn", onclick: () => openEditor(idx) }, "Edit"),
          h("button", { type: "button", class: "text-btn", onclick: async () => { const next = getAgents().filter((_, i) => i !== idx); await persist(next); } }, "Remove")))),
    ];
    listEl.replaceChildren(...rows);
    editorWrap.hidden = !editorOpen;
    addTrigger.hidden = editorOpen;
  }

  updateChannelHint();
  draw();
  return h("div", {}, listEl, editorWrap, addTrigger);
}

const HIDDEN = new Set(["google_refresh_token", "extra_agents"]);

/** Builds the form for a section: {el, views, sync}. */
export function sectionForm(sec, { onChange, ready }) {
  const views = {};
  const live = {}; // what is typed now, saved or not: drives the example and the hidden fields
  const read = (k) => (live[k] !== undefined ? live[k] : valueOf(k));
  let google = null, discord = null;
  const made = [];
  const make = (f, opts = {}) => {
    const v = fieldView(f, { ...opts, onChange: (k, val, typing) => {
      live[k] = val;
      sync();
      if (!typing && k === "calendar_write" && google) setTimeout(google.again, 0);
      onChange();
      if (!typing && k === "discord_bot_token" && val && discord) waitSaved("discord_bot_token", discord.tokenChanged);
    } });
    made.push(v);
    return v;
  };
  const waitSaved = (key, fn) => { let n = 0; const t = setInterval(() => { if (has(key) || ++n > 40) { clearInterval(t); if (has(key) && !store.errors[key]) fn(); } }, 100); };

  for (const f of sec.fields) {
    if (HIDDEN.has(f.key)) continue;
    if (f.key === "mail_password") {
      // The place to get the password differs per provider, and the schema has one link.
      views[f.key] = make(f, { link: "", help: "" });
      continue;
    }
    views[f.key] = make(f, sec.id === "discord" ? { link: "" } : {}); // the numbered guide has the link
  }

  const el = h("div", { class: "fields" });
  const custom = {
    about: () => {
      const tzView = views.timezone;
      if (tzView && views.location) {
        const tzInput = tzView.el.querySelector("input");
        if (tzInput && !tzInput.value) tzInput.value = localZone();
        const tzLabel = h("b", {}, zoneDisplayName(tzView.read() || localZone()));
        const changeBtn = h("button", { type: "button", class: "text-btn tz-change" }, "Change");
        let showTz = false;
        tzView.el.hidden = true;
        changeBtn.addEventListener("click", () => {
          showTz = !showTz;
          tzView.el.hidden = !showTz;
          changeBtn.textContent = showTz ? "Done" : "Change";
          if (showTz) tzView.focus();
          else tzLabel.textContent = zoneDisplayName(tzView.read() || localZone());
        });
        if (tzInput) tzInput.addEventListener("change", () => { tzLabel.textContent = zoneDisplayName(tzView.read() || localZone()); });
        const inferred = h("div", { class: "inferred" }, h("span", {}, "Time zone from this computer: ", tzLabel), changeBtn);
        views.location.el.append(inferred);
      }
      return ["owner_name", "location", "timezone", "household_members", "help_topics", "about_extra"].map((k) => views[k]?.el).filter(Boolean);
    },
    claude: () => [claudePanel(views.claude_oauth_token), ...rest(["claude_oauth_token"], "Choose the models", true)],
    agents: () => [agentsPanel(views, onChange)],
    discord: () => {
      for (const f of sec.fields) views[`${f.key}!`] = () => make(f, { help: "" });
      discord = discordPanel(views);
      return [discord];
    },
    calendar: () => {
      google = googlePanel(ready);
      const guide = h("div", { class: "guide", "data-show": "google" }, h("h2", {}, "Make a Google sign-in for Karakos"),
        h("p", {}, "Google asks everyone who connects a private tool to register it once. It is free and takes four steps."),
        h("ol", { class: "how" },
          h("li", {}, outLink("https://console.cloud.google.com/apis/library/calendar-json.googleapis.com", "Open Google Calendar API"), " and choose Enable. Google may ask you to make a project first; any name will do."),
          h("li", {}, outLink("https://console.cloud.google.com/auth/audience", "Open the Audience page"), ". Google may first ask for an app name and your address. Choose External, then Publish app. Without Publish, Google ends the sign-in after 7 days."),
          h("li", {}, outLink("https://console.cloud.google.com/auth/clients", "Open the Clients page"), ", choose Create client, and pick Desktop app."),
          h("li", {}, "Copy the client ID and the client secret into the two boxes below.")));
      const order = ["calendar_mode", "calendar_links", "google_client_id", "google_client_secret", "google_calendar_id", "caldav_url", "caldav_user", "caldav_password", "calendar_write"];
      const known = order.map((k) => views[k]).filter(Boolean);
      const others = made.filter((v) => !known.includes(v));
      const out = [known[0].el, guide, ...known.slice(1).map((v) => v.el), ...others.map((v) => v.el), google];
      return out;
    },
    mail: () => {
      const spot = h("div", { class: "swap" });
      const drawHelp = () => {
        const p = APP_PASSWORD[read("mail_provider")];
        spot.replaceChildren(...(p ? [h("p", { class: "help" }, p[1]), h("p", { class: "find" }, outLink(p[0], "Make an app password"))] : [h("p", { class: "help" }, "Use an app password if your provider offers one, not your normal password.")]));
      };
      views.mail_password.el.insertBefore(spot, views.mail_password.el.children[1]);
      views.mail_password.swap = drawHelp;
      drawHelp();
      return rest([]);
    },
  };

  function rest(skip, advTitle = "More settings", alwaysFold = false) {
    const mine = made.filter((v) => !skip.includes(v.field.key));
    const plain = mine.filter((v) => !v.field.advanced), adv = mine.filter((v) => v.field.advanced);
    if (!plain.length && !alwaysFold) return adv.map((v) => v.el);
    return [...plain.map((v) => v.el), adv.length ? more(adv, advTitle) : null];
  }
  const more = (adv, title = "More settings") => {
    const det = h("details", { class: "more" }, h("summary", {}, icon("next"), title), h("div", { class: "more-body" }, adv.map((v) => v.el)));
    det.open = adv.some((v) => store.errors[v.field.key]);
    return det;
  };

  if (sec.id === "agents" && views.primary_agent_name) {
    const i = views.primary_agent_name.el.querySelector("input");
    if (i) i.placeholder = valueOf("system_name") || "Hearth";
  }
  el.append(...(custom[sec.id] ? custom[sec.id]() : rest([])).filter(Boolean));

  function sync() {
    for (const v of made) {
      if (sec.id === "about" && v.field.key === "timezone") continue;
      v.sync(read);
    }
    if (google) {
      const on = read("calendar_mode") === "google";
      google.hidden = !on;
      el.querySelector(".guide").hidden = !on;
    }
    views.mail_password?.swap?.();
  }
  sync();

  return {
    el, read,
    pending() {
      const out = {};
      for (const v of made) {
        if (!v.el.isConnected && !v.field.advanced) continue;
        if (!visible(v.field, read)) continue;
        const val = v.pending();
        if (val !== null && val !== (store.values[v.field.key] || v.field.default || "")) out[v.field.key] = val;
      }
      return out;
    },
    // Shows every problem and moves to the first. True when there is none.
    show(errs) {
      const all = { ...errs };
      for (const k of missing(sec)) if (!all[k]) all[k] = needText(sec.fields.find((f) => f.key === k) || { label: k });
      if (sec.id === "claude" && all.claude_oauth_token) all.claude_oauth_token = "Sign in to Claude to continue.";
      let first = null;
      for (const v of made) {
        const e = visible(v.field, read) ? all[v.field.key] : "";
        v.showError(e || "");
        if (e && !first && v.el.isConnected && v.el.offsetParent) first = v;
      }
      el.querySelectorAll(".panel-err").forEach((n) => n.remove());
      const keys = Object.keys(all).filter((k) => sec.fields.some((f) => f.key === k && visible(f, read)));
      if (keys.length && !first) {
        const spot = el.querySelector(`[data-key="${keys[0]}"]`);
        const n = note("bad", all[keys[0]]); n.classList.add("panel-err"); n.tabIndex = -1;
        if (sec.id === "discord") n.lastChild.textContent = "Finish the open step above to continue.";
        (spot && spot.offsetParent && sec.id !== "discord" ? spot : el).append(n);
        n.scrollIntoView({ block: "center" }); n.focus();
      } else if (first) { first.el.closest("details")?.setAttribute("open", ""); first.focus(); }
      return keys.length === 0;
    },
    settle() { made.forEach((v) => v.settle()); },
  };
}
