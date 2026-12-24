// How each section is laid out, and the example beside it. A section or field
// that is not named here still appears, drawn from the schema alone.
import { h, icon, outLink } from "./dom.js";
import { fieldView, localZone, needText } from "./fields.js";
import { claudePanel, discordPanel, googlePanel, note } from "./signin.js";
import { has, missing, store, valueOf, visible } from "./store.js";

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

const ASIDE = {
  basics(v) {
    const zone = v("timezone") || localZone();
    let now = "";
    try { now = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", timeZone: zone }).format(new Date()); } catch { /* not a time zone yet */ }
    const sys = v("system_name") || "Hearth", me = v("owner_name") || "Alex", place = v("location");
    return [h("h2", {}, "How it will sound"),
      quote(me, `${sys}, what time is it?`, true),
      quote(sys, now ? `It is ${now}${place ? ` in ${place.split(",")[0]}` : ""}, ${me}.` : "I do not know that time zone yet.")];
  },
  claude: () => allow("Your sign-in", [[true, "Stays on this computer"], [true, "Uses the Claude plan you already have"], [true, "Needs no separate key and brings no second bill"]]),
  discord: () => [h("h2", {}, "The page you are looking for"), portal()],
  agents(v) {
    const sys = v("primary_agent_name") || v("system_name") || "Hearth";
    return [h("h2", {}, "Who does what"), h("ul", { class: "crew" }, [
      [true, sys, "Talks with you and does the work"], [true, v("monitor_agent_name") || "monitor", "Watches that everything runs"],
      [v("builder_enabled") === "true", "Builder", "Writes code when asked"], [v("reviewer_enabled") === "true", "Reviewer", "Checks what the builder made"],
    ].map(([on, name, what]) => h("li", { class: on ? "is-on" : "" }, h("strong", {}, name), h("span", {}, on ? what : "Off"))))];
  },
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

const HIDDEN = new Set(["google_refresh_token"]);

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
    claude: () => [claudePanel(views.claude_oauth_token), ...rest(["claude_oauth_token"])],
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

  function rest(skip) {
    const mine = made.filter((v) => !skip.includes(v.field.key));
    const plain = mine.filter((v) => !v.field.advanced), adv = mine.filter((v) => v.field.advanced);
    if (!plain.length) return adv.map((v) => v.el);
    return [...plain.map((v) => v.el), adv.length ? more(adv) : null];
  }
  const more = (adv) => {
    const det = h("details", { class: "more" }, h("summary", {}, icon("next"), "More settings"), h("div", { class: "more-body" }, adv.map((v) => v.el)));
    det.open = adv.some((v) => store.errors[v.field.key]);
    return det;
  };

  if (sec.id === "agents" && views.primary_agent_name) {
    const i = views.primary_agent_name.el.querySelector("input");
    if (i) i.placeholder = valueOf("system_name") || "Hearth";
  }
  el.append(...(custom[sec.id] ? custom[sec.id]() : rest([])).filter(Boolean));

  function sync() {
    for (const v of made) v.sync(read);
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
