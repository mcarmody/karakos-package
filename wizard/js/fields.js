import { h, icon, outLink, uid } from "./dom.js";
import { isSecret, save, store, valueOf, visible } from "./store.js";

const optionalHome = (f) => store.schema.some((x) => x.optional && x.fields.includes(f));

const MAX_RADIO = 8;
const zoneList = () => { try { return Intl.supportedValuesOf("timeZone"); } catch { return []; } };
export const localZone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { return ""; } };

const PLACEHOLDER = {
  system_name: "Hearth", owner_name: "Maya", location: "Port Ellery, Oregon",
  household_members: "Names, allergies, pets.",
  about_extra: "For example: I run a small bakery and start work at 4 in the morning.",
  assistant_character: "No exclamation marks. If I am about to forget something, say so.",
  mail_address: "alex@example.com",
  mail_imap_host: "imap.example.com", mail_smtp_host: "smtp.example.com",
  ha_url: "http://homeassistant.local:8123", caldav_url: "https://caldav.example.com",
  github_repos: "owner/name", calendar_links: "https://calendar.google.com/calendar/ical/…/basic.ics",
  notify_url: "https://ntfy.sh/your-topic",
};
const UNIT = {
  outage_alert_after_s: "seconds", message_retention_days: "days", tool_audit_retention_days: "days",
};
const LINK_TEXT = (url) => {
  try { return `Open ${new URL(url).hostname.replace(/^www\./, "")}`; } catch { return "Where to find this"; }
};

/**
 * One field from the schema. Returns {el, field, read, dirty, showError, focus, sync}.
 * It saves itself when the person leaves it.
 */
export function fieldView(field, { onChange = () => {}, label, help, link, placeholder } = {}) {
  const f = field;
  const id = uid(f.key);
  const secret = isSecret(f);
  const err = h("p", { class: "err", id: `${id}-err`, role: "alert", hidden: true });
  const helpText = help === undefined ? f.help : help;
  const helpEl = helpText ? h("p", { class: "help", id: `${id}-help` }, helpText) : null;
  const href = link === undefined ? f.link : link;
  const described = [helpEl && `${id}-help`, `${id}-err`].filter(Boolean).join(" ");
  let control, read, focusEl, replacing = false;

  const commit = async () => {
    const v = read();
    if (v === null) return;
    if (!secret && v === (store.values[f.key] || "")) return;
    if (secret && !v) return;
    onChange(f.key, v);
    try {
      const errs = await save({ [f.key]: v });
      view.showError(errs[f.key] || "");
      if (secret && !errs[f.key]) { replacing = false; drawSecret(); }
    } catch { /* the banner says why; the value stays in the box */ }
  };

  // Marked only where it can truly be left empty: a field that appears because of a choice is needed.
  const optional = !f.required && !secret && !f.show_if && !f.default && !["choice", "bool", "timezone"].includes(f.type) && !optionalHome(f);
  const labelText = [label || f.label, optional ? h("span", { class: "opt" }, " optional") : null];

  function box(type, extra = {}) {
    const el = h(type === "multiline" ? "textarea" : "input", {
      id, name: f.key, class: "input", "aria-describedby": described, autocomplete: "off", autocapitalize: "none",
      spellcheck: "false", placeholder: placeholder || PLACEHOLDER[f.key] || null, ...extra,
    });
    el.addEventListener("change", commit);
    el.addEventListener("input", () => { view.showError(""); onChange(f.key, el.value.trim(), true); });
    return el;
  }

  const slot = h("div", { class: "control" });
  function drawSecret() {
    if (store.saved.has(f.key) && !replacing) {
      read = () => null;
      const again = h("button", { type: "button", class: "btn quiet", onclick: () => { replacing = true; drawSecret(); focusEl.focus(); } },
        "Replace", h("span", { class: "sr" }, ` ${f.label}`));
      const drop = h("button", { type: "button", class: "btn quiet", onclick: async () => {
        try { await save({ [f.key]: "" }); onChange(f.key, ""); drawSecret(); focusEl.focus(); } catch { /* banner */ }
      } }, "Remove", h("span", { class: "sr" }, ` ${f.label}`));
      focusEl = again;
      slot.replaceChildren(h("div", { class: "saved" }, h("span", { class: "saved-text" }, icon("check"), "Saved, and kept hidden"), again, f.required ? null : drop));
      return;
    }
    if (f.type === "multiline") {
      const el = box("multiline", { rows: 3 });
      focusEl = el; read = () => el.value.trim();
      slot.replaceChildren(el);
      return;
    }
    const el = box("input", { type: "password", autocomplete: "new-password" });
    const eye = h("button", { type: "button", class: "peek", "aria-pressed": "false", onclick: () => {
      const show = el.type === "password";
      el.type = show ? "text" : "password";
      eye.setAttribute("aria-pressed", String(show));
      eye.textContent = show ? "Hide" : "Show";
    } }, "Show");
    focusEl = el; read = () => el.value.trim();
    slot.replaceChildren(h("div", { class: "joined" }, el, eye));
  }

  let el;
  if (f.type === "chips") {
    const chosen = new Set((store.values[f.key] || "").replace(/\|/g, "\n").split("\n").map((x) => x.trim()).filter(Boolean));
    const inputs = f.choices.map((c) => h("input", { type: "checkbox", name: f.key, value: c.value, checked: chosen.has(c.value), onchange: commit }));
    read = () => inputs.filter((i) => i.checked).map((i) => i.value).join("\n");
    focusEl = inputs[0];
    el = h("fieldset", { class: "field", "data-key": f.key, "aria-describedby": described },
      h("legend", { class: "label" }, label || f.label, h("span", { class: "opt" }, " optional")), helpEl,
      h("div", { class: "chips" }, f.choices.map((c, i) => h("label", { class: "chip" }, inputs[i], icon("check"), c.label))),
      err);
  } else if (f.type === "bool") {
    const input = h("input", { type: "checkbox", role: "switch", id, name: f.key, "aria-describedby": described, checked: valueOf(f.key) === "true", onchange: commit });
    read = () => String(input.checked);
    focusEl = input;
    el = h("div", { class: "field bool", "data-key": f.key },
      h("label", { class: "switch", for: id }, h("span", { class: "switch-text" }, h("span", { class: "label" }, label || f.label), helpEl), input, h("span", { class: "track", "aria-hidden": "true" })),
      err);
  } else if (f.type === "choice" && f.choices.length <= MAX_RADIO) {
    const inputs = f.choices.map((c) => h("input", { type: "radio", name: id, value: c.value, checked: valueOf(f.key) === c.value, onchange: commit }));
    read = () => { const on = inputs.find((i) => i.checked); return on ? on.value : ""; };
    focusEl = inputs[0];
    const hasSub = f.sublabels && Object.keys(f.sublabels).length > 0;
    const isVoices = f.key === "assistant_voice";
    const long = !isVoices && (f.choices.some((c) => c.label.length > 26) || f.choices.length < 3);
    el = h("fieldset", { class: "field", "data-key": f.key, "aria-describedby": described },
      h("legend", { class: "label" }, label || f.label), helpEl,
      h("div", { class: `choices ${isVoices ? "voices" : long ? "is-list" : ""}` }, f.choices.map((c, i) => h("label", { class: "choice" }, inputs[i], h("span", {}, c.label, hasSub && f.sublabels[c.value] ? h("span", { class: "choice-sub" }, f.sublabels[c.value]) : null)))),
      err);
  } else {
    if (secret) drawSecret();
    else if (f.type === "choice") {
      control = h("select", { id, name: f.key, class: "input", "aria-describedby": described, onchange: commit },
        f.choices.map((c) => h("option", { value: c.value, selected: valueOf(f.key) === c.value }, c.label)));
      read = () => control.value;
    } else if (f.type === "multiline") {
      control = box("multiline", { rows: 3 });
      control.value = (store.values[f.key] || "").replace(/\|/g, "\n");
      read = () => control.value.split("\n").map((x) => x.trim()).filter(Boolean).join("\n");
    } else {
      const num = ["int", "money", "snowflake"].includes(f.type);
      control = box("input", {
        type: f.type === "email" ? "email" : f.type === "url" ? "url" : "text",
        inputmode: f.type === "money" ? "decimal" : num ? "numeric" : null,
        class: `input ${num ? "num" : ""} ${["int", "money"].includes(f.type) || UNIT[f.key] ? "short" : ""}`,
      });
      control.value = valueOf(f.key);
      read = () => control.value.trim();
      if (f.type === "timezone") {
        if (!control.value) control.value = localZone();
        const list = h("datalist", { id: `${id}-zones` }, zoneList().map((z) => h("option", { value: z })));
        control.setAttribute("list", `${id}-zones`);
        slot.append(list);
      }
    }
    if (control) {
      focusEl = control;
      const unit = UNIT[f.key];
      slot.prepend(f.type === "money" ? h("div", { class: "joined" }, h("span", { class: "affix", "aria-hidden": "true" }, "$"), control)
        : unit ? h("div", { class: "joined" }, control, h("span", { class: "affix" }, unit)) : control);
    }
    el = h("div", { class: "field", "data-key": f.key },
      h("label", { class: "label", for: id }, labelText), helpEl,
      href ? h("p", { class: "find" }, outLink(href, LINK_TEXT(href))) : null, slot, err);
  }

  const view = {
    el, field: f,
    read: () => read(),
    // null: nothing to send
    pending() {
      const v = read();
      if (v === null || (secret && !v)) return null;
      return v;
    },
    showError(text) {
      err.textContent = text || "";
      err.hidden = !text;
      el.classList.toggle("is-bad", Boolean(text));
      const target = el.querySelector("input,textarea,select");
      if (target) { if (text) target.setAttribute("aria-invalid", "true"); else target.removeAttribute("aria-invalid"); }
    },
    focus: () => focusEl && focusEl.focus(),
    sync(readKey) { el.hidden = !visible(f, readKey); },
    settle() { if (secret) { replacing = false; drawSecret(); } },
  };
  if (store.errors[f.key]) view.showError(store.errors[f.key]);
  return view;
}

// "Type a value for" reads the same for every field, so no field needs its own sentence.
export const needText = (f) => (f.key === "owner_name" ? "Fill in your name to continue." : f.key === "google_refresh_token" ? "Sign in with Google to continue."
  : f.type === "secret" ? `Paste the ${lower(f.label)} to continue.` : `Fill in the ${lower(f.label)} to continue.`);
const lower = (t) => (/^[A-Z][a-z]/.test(t) && !/^(Discord|Google|Claude|GitHub|Home Assistant)/.test(t) ? t[0].toLowerCase() + t.slice(1) : t);
