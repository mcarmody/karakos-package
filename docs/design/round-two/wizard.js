// Setup pages, round two, drawn on the shipped stylesheet. ?p=<page>
import { h, s, icon, mark, outLink } from "./vendor/dom.js";
const q = new URLSearchParams(location.search), p = q.get("p") || "start";
const app = document.getElementById("app");
const NEED = [["about", "About you"], ["assistant", "Your assistant"], ["claude", "Claude"], ["discord", "Discord"]];
const AFTER = [["agents", "More agents"], ["connect", "Connect more"], ["review", "Review and install"]];
const order = ["start", ...NEED.map((x) => x[0]), ...AFTER.map((x) => x[0])];
const btn = (t, c = "") => h("button", { type: "button", class: `btn ${c}` }, t);
const link = (t, c = "btn quiet") => h("a", { href: "#", class: c }, t);
const field = (label, help, control, opt) => h("div", { class: "field" }, h("label", { class: "label" }, label, opt ? h("span", { class: "opt" }, " optional") : null), help ? h("p", { class: "help" }, help) : null, h("div", { class: "control" }, control));
const input = (v, ph) => h("input", { class: "input", value: v || "", placeholder: ph || null });
const area = (v, ph, rows = 4) => h("textarea", { class: "input", rows, placeholder: ph || null }, v || "");
const quote = (who, t, me) => h("div", { class: `say ${me ? "is-me" : ""}` }, h("span", { class: "say-who" }, who), h("p", {}, t));
const more = (t, ...kids) => h("details", { class: "more" }, h("summary", {}, icon("next"), t), h("div", { class: "more-body" }, kids));
const radio = (name, t, on, sub) => h("label", { class: "choice" }, h("input", { type: "radio", name, checked: on }), h("span", {}, t, sub ? h("span", { class: "help", style: "display:block;font-weight:400" }, sub) : null));
const sw = (on, label) => h("label", { class: "switch" }, h("input", { type: "checkbox", checked: on, "aria-label": label }), h("span", { class: "track" }));

function rail() {
  const i = p === "done" ? 99 : order.indexOf(p);
  const item = ([id, t], small) => { const st = i > order.indexOf(id) ? "done" : "todo"; return h("a", { href: "#", class: `rail-item is-${st} ${small ? "is-small" : ""}`, "aria-current": id === p ? "step" : null }, h("span", { class: "dot" }, st === "done" ? icon("check") : null), h("span", {}, t)); };
  const done = Math.min(4, Math.max(0, i - 1));
  const list = h("div", { class: "rail-list" }, NEED.map((x) => item(x)), AFTER.map((x) => item(x)));
  const all = [...NEED, ...AFTER].find((x) => x[0] === p);
  return h("nav", { class: "rail" }, h("div", { class: "brand" }, mark(p === "done" ? 6 : Math.round(done / 4 * 5), false), h("div", {}, h("strong", {}, "Karakos"), h("span", {}, p === "done" ? "Ready" : `${done} of 4 needed steps done`))), list,
    h("details", { class: "rail-menu" }, h("summary", {}, h("span", {}, p === "done" ? "Finished" : all ? all[1] : "Before you start"), h("span", { class: "rail-all" }, "All steps", icon("down")))),
    h("p", { class: "rail-foot" }, p === "done" ? "" : "What you enter is saved on this computer as you go. You can close this page and come back."));
}
function page({ title, intro, body, side, foot, cls = "" }) {
  app.append(h("div", { class: "shell" }, rail(), h("main", { class: "stage" }, h("div", { class: `sheet ${cls}` }, h("header", { class: "head" }, h("h1", {}, title), intro ? h("p", { class: "intro" }, intro) : null), h("div", { class: "cols" }, h("div", { class: "col" }, body), side ? h("aside", { class: "aside" }, side) : null)), foot ? h("footer", { class: "foot" }, h("div", { class: "foot-in" }, foot)) : null)));
}
const aside = (...k) => h("div", { class: "aside-in" }, k);
const chip = (t, on) => h("label", { class: "chip" }, h("input", { type: "checkbox", checked: on }), icon("check"), t);
const conn = (t, d, st, cls = "off") => h("li", {}, h("a", { href: "#", class: "conn" }, h("span", { class: "conn-main" }, h("strong", {}, t), h("span", {}, d)), h("span", { class: `state is-${cls}` }, cls === "done" ? icon("check") : null, st), icon("next")));

/* ---------- the approval page: served by the Karakos app, outside the virtual machine ---------- */
const FOLD = () => h("span", { class: "fold" });
const seg = (on) => h("div", { class: "seg", role: "radiogroup" }, ["Look only", "Look and change"].map((t, i) => h("label", {}, h("input", { type: "radio", name: "acc", checked: i === on }), t)));
const reason = (t) => h("div", { class: "reason" }, h("span", {}, "Hearth says"), h("p", {}, t));
const what = (rows) => h("dl", { class: "what" }, rows.map(([a, b, c]) => h("div", {}, h("dt", {}, a), h("dd", {}, b, c ? h("small", {}, c) : null))));
function phone(kids, foot) { app.append(h("div", { class: "phone" }, h("header", { class: "ask-band" }, mark(6), h("div", {}, h("b", {}, "Karakos"), h("span", {}, "on Maya's Mac mini"))), h("main", { class: "ask" }, kids), foot ? h("div", { class: "ask-foot" }, h("div", {}, foot)) : null)); }
const askBody = () => [h("h1", {}, "Hearth asks for a folder"), reason("I can look through it and pick the best school photos of each year."),
  what([["Folder", "Family photos", "Pictures, in Maya's home folder"], ["Holds", "3,412 files, 18.6 GB"]]),
  h("div", {}, h("span", { class: "label" }, "Hearth may"), seg(0), h("p", { class: "help", style: "margin-top:8px" }, "Look only: it can read and copy the files, and cannot change them.")),
  h("p", { class: "help" }, "Hearth stops for a restart after it finishes its current work, then carries on.")];
const result = (kind, ic, title, ...t) => [h("span", { class: `notice-mark is-${kind}` }, ic), h("h1", {}, title), ...t.map((x) => (typeof x === "string" ? h("p", { class: "help", style: "font-size:1rem" }, x) : x))];
const progress = (l) => h("ol", { class: "prog" }, l.map(([st, t]) => h("li", { class: `is-${st}` }, h("span", { class: "dot" }, st === "done" ? icon("check") : h("span", { class: "spin" })), h("span", {}, t))));

const pages = {
  start: () => page({ cls: "stagewide", title: "Meet your household assistant",
    body: [h("p", { class: "lead" }, "Karakos is a small team of AI agents that lives on your own computer. You write to it as you would to a person. It looks things up, keeps plans and lists, and carries on with long jobs while you do something else."),
      h("dl", { class: "facts" }, [
        ["It remembers", "What you tell it stays on this computer. You can look through all of it, and tell it to forget."],
        ["It shows its work", "You see each step in Discord while it works, and you can stop it."],
        ["It asks first", "It sees only the folders, mail and calendars that you connect. You choose what it may change."],
        ["It uses Claude", "It thinks with your own Claude plan. Your messages, and the files it reads, go to Anthropic, the maker of Claude."], ["Have ready", "A paid Claude plan and a Discord account, which is free. Mail, calendar and the rest can wait."]].map(([a, b]) => h("div", {}, h("dt", {}, a), h("dd", {}, b)))),
      h("div", { class: "acts" }, btn("Start", "main big"))],
    side: aside(h("h2", {}, "A normal evening"), h("div", { class: "talk" }, quote("You", "Nana Bea comes on Sunday. What can we cook that Iris can eat?", true), quote("Hearth", "The lemon chicken from March: no nuts, and Nana Bea asked for the recipe. You have everything but the lemons."), quote("You", "Put lemons on the list and remind me at 3.", true), quote("Hearth", "Done. Lemons are on the list, and I will remind you on Sunday at 3 pm.")), h("p", { class: "cap", style: "font-size:.86rem" }, "An example. Your assistant gets its own name in a moment.")) }),
  about: () => page({ title: "About you", intro: "Only your name is needed. The more it knows, the less you have to explain later.",
    body: h("div", { class: "fields" }, field("Your name", "What it calls you.", input("Maya")),
      h("div", { class: "field" }, h("label", { class: "label" }, "Where you live"), h("p", { class: "help" }, "For weather, shops and opening hours. City and region are enough."), h("div", { class: "control" }, input("Port Ellery, Oregon")), h("div", { class: "inferred" }, h("span", {}, "Time zone from this computer: ", h("b", {}, "Pacific Time")), h("a", { href: "#", class: "link" }, "Change"))),
      field("Who else is at home?", "Names, and anything it should know: ages, allergies, pets.", area("My husband Tomas and our daughter Iris (9). Iris is allergic to nuts.", null, 3), true),
      h("fieldset", { class: "field" }, h("legend", { class: "label" }, "What should it help with?", h("span", { class: "opt" }, " optional")), h("p", { class: "help" }, "This says where to start. It is not a limit."), h("div", { class: "chips" }, [["Plans and calendar", 1], ["Mail"], ["Meals and shopping", 1], ["Home devices"], ["Research"], ["Money"], ["Code"], ["Learning"], ["Work", 1]].map(([t, on]) => chip(t, !!on)))),
      field("Anything else?", null, area("", "For example: I run a small bakery and start work at 4 in the morning.", 3), true)),
    side: aside(h("h2", {}, "What it does with this"), h("p", {}, "It starts out knowing it, so your first conversation is not an interview."), h("p", {}, "It is saved as plain text on this computer. Tell your assistant when something changes, and it corrects its notes.")),
    foot: [link("Back"), btn("Continue", "main")] }),
  assistant: () => page({ title: "Your assistant", intro: "Its name, how it talks, and how much it does without asking.",
    body: h("div", { class: "fields" }, field("Name", "Everyone at home uses this name.", input("Hearth")),
      h("fieldset", { class: "field" }, h("legend", { class: "label" }, "How should it talk?"), h("div", { class: "choices voices" }, radio("v", "Plain", false, "Short, no small talk"), radio("v", "Warm", true, "Friendly, still brief"), radio("v", "Dry", false, "Some wit, no fuss"), radio("v", "Formal", false, "Polite and complete"))),
      field("In your own words", "Its character, words to avoid, languages.", area("No exclamation marks. If I am about to forget something, say so.", null, 3), true),
      h("fieldset", { class: "field" }, h("legend", { class: "label" }, "Before it changes something for you"), h("p", { class: "help" }, "For example, before it moves an event or answers a mail."), h("div", { class: "choices is-list" }, radio("a", "Ask me first", true), radio("a", "Go ahead, then tell me", false)))),
    side: aside(h("h2", {}, "How it will sound"), h("div", { class: "talk" }, quote("Maya", "Is tomorrow busy?", true), quote("Hearth", "A bit, but it fits. Dentist at 9:30, then nothing until Iris's recital at 4. You wanted to pick up flowers for that.")), h("p", { class: "cap", style: "font-size:.86rem" }, "An example in the voice you choose. You can change it at any time: just tell it.")),
    foot: [link("Back"), btn("Continue", "main")] }),
  claude: () => page({ title: "Claude", intro: "Karakos thinks with Claude, on your own plan.",
    body: [h("div", { class: "panel" }, h("h2", {}, "Sign in to Claude"), h("p", { class: "help" }, "A tab opens at Claude. Sign in there, and Claude shows you a code to paste back here."), h("div", { class: "acts" }, btn("Sign in to Claude", "main")), btn("I already have a Claude token", "text")), more("Choose the models")],
    side: aside(h("h2", {}, "Your sign-in"), h("ul", { class: "allow" }, ["Stays on this computer", "Uses the Claude plan you already have", "Needs no separate key and brings no second bill"].map((t) => h("li", { class: "is-on" }, icon("check"), h("span", {}, t))))), foot: [link("Back"), btn("Continue", "main")] }),
  agents: () => page({ title: "More agents", intro: "Two agents always run. Add others if you have a job for them, now or later.",
    body: [h("div", {}, [["H", "Hearth", "Talks with you, does the work, and hands jobs to the others.", null, 1], ["M", "Monitor", "Watches that everything runs, and warns you.", null], ["B", "Builder", "Writes and changes code when you ask for it.", false], ["R", "Reviewer", "Checks what the builder made.", false], ["S", "Sprout", "Looks after the garden diary and the watering plan. In #sprout.", "edit"]].map(([a, n, d, on, first]) => h("div", { class: "agent" }, h("span", { class: `avatar ${first ? "is-first" : ""}` }, a), h("div", {}, h("strong", {}, n), h("p", { class: "help" }, d)), on === null ? h("span", { class: "always" }, "Always on") : on === "edit" ? h("a", { href: "#", class: "link always" }, "Edit") : sw(on, n)))),
      h("div", { class: "editor" }, h("h2", {}, "New agent"), field("Name", null, input("Ledger")), field("What is its job?", "Write it as you would tell a person. This becomes its instructions.", area("Keep the bakery's books. Every Friday, list the invoices that are not paid yet.", null, 3)), field("How should it talk?", null, h("select", { class: "input" }, h("option", {}, "Like Hearth"))),
        h("div", { class: "field" }, h("label", { class: "label" }, "Where you talk with it"), h("p", { class: "help" }, "It answers everything in its own channel."), h("div", { class: "joined-row" }, h("select", { class: "input" }, h("option", {}, "New channel #ledger")))), h("div", { class: "acts" }, btn("Cancel", "quiet"), btn("Add Ledger", "main")))],
    side: aside(h("h2", {}, "One or several?"), h("p", {}, "One assistant can do all of this. A second agent helps when a job has its own channel, its own memory of what was said, or its own way of talking."), h("p", {}, "Every agent uses your Claude plan. More agents use more of it.")),
    foot: [link("Back"), btn("Continue", "main")] }),
  connect: () => page({ title: "Connect more", intro: "All of these are optional, and you can come back to any of them later.",
    body: [h("h2", { class: "group" }, "Services"), h("ul", { class: "conns" }, conn("Mail", "Read, draft or send, as you allow", "Not connected"), conn("Calendar", "Google, iCloud, or a private link", "Connected", "done"), conn("Home Assistant", "See and switch devices", "Not connected"), conn("Alerts", "A push message when Discord is out of reach", "Not connected"), conn("GitHub", "Read your repositories", "Not connected")),
      h("h2", { class: "group" }, "Settings"), h("ul", { class: "conns" }, conn("Spending limits", "The agents stop when they reach one", "$25 a day, $500 a month"))],
    foot: [link("Back"), btn("Continue to review", "main")] }),
  review: () => page({ title: "Ready to install", intro: "Check the list, then install. You can change all of this later.",
    body: [["About you", [["Your name", "Maya"], ["Where you live", "Port Ellery, Oregon. Pacific Time"], ["At home", "My husband Tomas and our daughter Iris (9). Iris is allergic to nuts."], ["Help with", "Plans and calendar, Meals and shopping, Work"]]],
      ["Your assistant", [["Name", "Hearth"], ["Talks", "Warm. No exclamation marks. If I am about to forget something, say so."], ["Changes things", "Asks first"]]], ["Claude", [["Sign-in", "Saved, hidden"], ["Model", "Sonnet"]]], ["Discord", [["Bot", "Hearth"], ["Server", "Okafor-Reyes home"], ["Conversation", "#general"], ["Alerts", "#signals"]]], ["More agents", [["Sprout", "#sprout"], ["Ledger", "#ledger"]]], ["Calendar", [["Connected with", "A private calendar link"]]], ["Spending limits", [["Daily", "$25"], ["Monthly", "$500"]]]].map(([t, rows]) => h("section", { class: "rev" }, h("div", { class: "rev-head" }, h("h2", {}, t), h("a", { href: "#", class: "link" }, "Change")), h("dl", {}, rows.map(([a, b]) => h("div", {}, h("dt", {}, a), h("dd", {}, b)))))),
    foot: [link("Back"), btn("Install Karakos", "main")] }),
  done: () => page({ title: "Hearth is running", intro: "It has just written to you in Discord.",
    body: [h("div", { class: "talk" }, quote("Hearth", "Good evening, Maya. I am Hearth. I know about Tomas, Iris and her nut allergy, and I can see your calendar. Shall I start with the meals for this week, or is there something more pressing?")), h("div", { class: "acts" }, btn("Answer in Discord", "main big"), btn("Open the dashboard", "big")),
      h("section", {}, h("h2", {}, "Sign-in for the dashboard"), h("p", { class: "help" }, "Save the password now. This page shows it once."), h("dl", { class: "keys", style: "margin-top:12px" }, [["Address", "http://127.0.0.1:3000"], ["User name", "admin"], ["Password", "••••••••••••••••"]].map(([a, b]) => h("div", {}, h("dt", {}, a), h("dd", { class: "addr" }, b), btn(a === "Password" ? "Show and copy" : "Copy", "quiet")))))],
    side: aside(h("h2", {}, "Try one of these"), h("ul", { class: "allow" }, ["What do you know about me?", "Plan three dinners without nuts.", "Every Sunday at 6, remind me to plan the week.", "Sort my recipes by season."].map((t) => h("li", { class: "is-on" }, h("span", {}, `“${t}”`))))) }),
  elsewhere: () => { app.append(h("main", { class: "sheet", style: "margin:0 auto;max-width:46rem" }, h("header", { class: "head" }, h("h1", {}, "Install Karakos somewhere else"), h("p", { class: "intro" }, "The installer always installs into the account that opens it. To keep Karakos apart from your own account, or on another computer, sign in there first.")),
    h("div", { class: "col", style: "margin-top:28px" },
      h("section", { class: "os" }, h("h2", {}, "A second account on a Mac"), h("ol", { class: "how" }, h("li", {}, "Open System Settings, then Users & Groups, and choose Add User. A Standard account is enough."), h("li", {}, "Sign in to the new account and open Karakos there."), h("li", {}, "Leave that account signed in. You can switch back to your own from the menu bar or the Lock Screen.")), h("p", {}, "Karakos starts when that account signs in, not when the Mac starts. After a restart, sign in to it once.")),
      h("section", { class: "os" }, h("h2", {}, "A second account on Windows"), h("ol", { class: "how" }, h("li", {}, "Open Settings, then Accounts, then Other users, and choose Add account."), h("li", {}, "Sign in to the new account and open KarakosSetup there. Windows may ask for an administrator's password."), h("li", {}, "Leave that account signed in. Use Switch user, not Sign out.")), h("p", {}, "Karakos starts when that account signs in.")),
      h("section", { class: "os" }, h("h2", {}, "A separate user on Linux"), h("p", { style: "margin-top:4px" }, "This works well: Linux can keep the user's programs running without anyone signed in."), h("span", { class: "cmd" }, "sudo adduser karakos\nsudo loginctl enable-linger karakos\nsudo machinectl shell karakos@"), h("p", {}, "In that shell, install Claude Code and Karakos as the Linux guide describes. Linux has the Local Install only.")),
      h("section", { class: "os" }, h("h2", {}, "Another computer"), h("p", { style: "margin-top:4px" }, "Open the installer on that computer, in person or over screen sharing. After that you can do everything from your own devices: talk in Discord, open the dashboard, and answer folder requests with a passkey."))))); },
  "ask": () => phone(askBody(), [btn("Refuse"), btn("Allow with passkey", "main")]),
  "ask-key": () => { phone(askBody(), [btn("Refuse"), btn("Allow with passkey", "main")]); app.append(h("div", { class: "scrim" }), h("div", { class: "sys" }, h("b", {}, "Use your passkey?"), s("svg", { class: "face", viewBox: "0 0 48 48", fill: "none", stroke: "currentColor", "stroke-width": "3", "stroke-linecap": "round" }, s("path", { d: "M4 14V9a5 5 0 0 1 5-5h5M34 4h5a5 5 0 0 1 5 5v5M44 34v5a5 5 0 0 1-5 5h-5M14 44H9a5 5 0 0 1-5-5v-5M16 17v4M32 17v4M25 17v9h-3M16 32c5 4 11 4 16 0" })), h("p", {}, "approve.okafor-reyes.example"), h("small", {}, "Drawn. The phone shows its own sheet here."))); },
  "ask-pick": () => phone([h("h1", {}, "Which folder?"), reason("Where do you keep the invoices for the bakery? I would like to read them to total the year."),
    h("div", { class: "dirs" }, h("span", { class: "crumb" }, h("a", { href: "#", class: "link", style: "min-height:44px;border:0;color:var(--accent)" }, "‹ Home folder"), h("strong", {}, "Documents")), [["Bakery", 0], ["Invoices 2026", 1], ["Recipes", 2], ["School", 0]].map(([t, st]) => h("a", { href: "#", class: st === 1 ? "is-on" : st === 2 ? "is-off" : "" }, FOLD(), t, st === 2 ? h("small", {}, "Already shared") : icon(st === 1 ? "check" : "next")))),
    h("p", { class: "help" }, "Hearth cannot see this list. It learns only the folder you allow.")], [btn("Refuse"), btn("Use Invoices 2026", "main")]),
  "ask-wait": () => phone([h("h1", {}, "Adding Family photos"), h("p", { class: "help", style: "font-size:1rem" }, "You allowed Hearth to look at it. You can close this page."), progress([["done", "Hearth finished its current work"], ["running", "Restarting the virtual machine"], ]), h("p", { class: "help" }, "Hearth does not answer until this is done. Messages wait for it.")]),
  "ask-ok": () => phone([result("ok", icon("check"), "Hearth has the folder", "It can look at Family photos and cannot change it. It is going on with the school photos."), what([["Allowed by", "Maya, with the passkey on this phone"], ["Undo", "Dashboard, Shared folders"]])], [h("a", { href: "#", class: "btn main solo" }, "Back to the chat")]),
  "ask-no": () => phone([result("bad", icon("dash"), "You refused", "Hearth does not get Family photos, and it has been told. Nothing on the computer changed.")], [h("a", { href: "#", class: "btn solo" }, "Back to the chat")]),
  "ask-old": () => phone([result("ok", icon("check"), "Already answered", "Tomas allowed this at 6:42 pm, look only. There is nothing left to do."), ], [h("a", { href: "#", class: "btn solo" }, "Open Shared folders")]),
  "ask-nokey": () => phone([h("h1", {}, "This device has no passkey yet"), h("p", {}, "Only a device that you added in the Karakos app can open this request."), h("ol", { class: "how" }, h("li", {}, "On the Mac, open Karakos in the menu bar. Over screen sharing works too."), h("li", {}, "Choose ", h("b", {}, "Answer from another device"), "."), h("li", {}, "Scan the code with this phone.")), h("p", { class: "help" }, "You can also answer this request there, in the Karakos app.")], [btn("Try my passkey again", "")]),
  "ask-fail": () => phone([...askBody().slice(0, 3), h("div", { class: "note is-bad" }, icon("alert"), h("div", {}, h("strong", {}, "The folder was not added"), h("p", {}, "The virtual machine did not start with it, so Karakos started it without. Hearth is running as before.")))], [btn("Refuse"), btn("Try again", "main")]),
};
(pages[p] || pages.start)();
document.body.dataset.ready = "1";
