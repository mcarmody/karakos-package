// Karakos.app and KarakosSetup.exe, round two. Words here are the copy; the report repeats the new ones.
import { h, s, icon, mark } from "./vendor/dom.js";
const btn = (t, cls = "") => h("span", { class: `b ${cls}` }, t);
const FOLD = () => h("i", { class: "fold" });
const pop = (t) => h("span", { class: "pop" }, t, icon("down"));
const chk = (on, t, help) => h("div", { class: "chkrow" }, h("i", { class: on ? "on" : "" }, on ? icon("check") : null), h("span", {}, t, help ? h("small", {}, help) : null));
const say = (rows) => h("div", { class: "say" }, rows.map(([a, b]) => h("div", {}, h("b", {}, a), h("span", {}, b))));
const folder = ([name, path, access, cls = ""]) => h("div", { class: `fr ${cls}` }, FOLD(), h("div", { class: "lab" }, h("b", {}, name), h("small", {}, path)), typeof access === "string" ? pop(access) : access);
const LOOK = "Look only", EDIT = "Look and change";
const kv = (rows) => h("div", { class: "rows kv" }, rows.map(([k, v, x]) => h("div", { class: "r" }, h("b", {}, k), h("span", { class: "grow" }, v), x ? h("span", {}, x) : null)));
const steps = (l) => h("ul", {}, l.map(([st, t]) => h("li", { class: st }, st === "done" ? icon("check") : h("i", { class: "spin" }), t)));
const bar = (n) => { const b = h("div", { class: "bar" }, h("i")); b.firstChild.style.width = `${n}%`; return b; };
const why = (who, t) => h("div", { class: "why" }, h("small", {}, `${who} says`), t);
function code() { // a drawing of a QR code, not a working one
  let z = 11; const r = () => ((z = (z * 48271) % 2147483647) / 2147483647); const c = [];
  const eye = (x, y) => c.push(s("path", { "fill-rule": "evenodd", d: `M${x} ${y}h7v7h-7zM${x + 1} ${y + 1}v5h5v-5zM${x + 2} ${y + 2}h3v3h-3z` }));
  eye(0, 0); eye(18, 0); eye(0, 18);
  for (let y = 0; y < 25; y++) for (let x = 0; x < 25; x++) { if ((x < 8 && y < 8) || (x > 16 && y < 8) || (x < 8 && y > 16)) continue; if (r() > 0.52) c.push(s("path", { d: `M${x} ${y}h1v1h-1z` })); }
  return s("svg", { class: "code", viewBox: "0 0 25 25", fill: "#1d1612" }, ...c);
}
const macTools = (sel) => h("div", { class: "tools" }, h("i", {}, "+"), h("i", { class: sel ? "" : "off" }, "−"), h("small", {}, "“Look and change” includes deleting."));
const recipes = ["Recipes", "~/Documents/Recipes", EDIT], photos = ["Family photos", "~/Pictures/Family photos", LOOK];
const PM = "This Mac", pc = "this PC";

const what = (os) => say([
  ["What it does", "Answers questions, keeps plans and lists, and works on longer jobs. It reads your mail and calendar if you connect them, and remembers what you tell it."],
  ["Where you talk", "In Discord, or in the dashboard in your browser."],
  ["What it needs", `A paid Claude plan and a free Discord account. It works while this ${os === "mac" ? "Mac" : "PC"} is on and awake.`]]);
const sizeRow = (os) => os === "mac"
  ? h("p", { class: "meta" }, "Uses 4 GB of memory and up to 30 GB of disk.", h("span", { class: "link" }, "Change…"))
  : null;

const mac = {
  welcome: { lit: 0, tall: 1, h: "Karakos is a household assistant of your own", p: "It is a small team of AI agents that lives on this Mac and thinks with Claude.", body: () => what("mac"), end: [btn("Continue", "main")] },
  where: { lit: 0, xl: 1, h: "Where should Karakos live?", p: "Both run in your own account, maya.", body: () => [h("div", { class: "pick" },
      h("div", { class: "opt on" }, h("i"), h("div", {}, h("b", {}, "Virtual Machine"), h("em", {}, "Recommended"), h("p", {}, "A separate computer inside this Mac. Karakos opens only the folders you share with it."), sizeRow("mac"))),
      h("div", { class: "opt" }, h("i"), h("div", {}, h("b", {}, "Local Install"), h("p", {}, "Directly on this Mac, as you. Karakos can open, change and delete any file that you can.")))),
      chk(false, "Open the dashboard from other devices at home", "They still need its password.")],
    end: [btn("Install it somewhere else…", "plain left"), btn("Back"), btn("Continue", "main")] },
  size: { lit: 0, sheet: 1, h: "How much of this Mac may it use?", p: "The standard sizes suit most homes. You can leave them.", tall: 1, body: () => h("div", { class: "rows" },
      [["Memory", "This Mac has 16 GB. More lets more agents work at once.", "4 GB"], ["Disk", "212 GB is free. It takes this space only as it fills.", "30 GB"], ["Processors", "This Mac has 8.", "2"]].map(([a, b, c]) => h("div", { class: "r" }, h("div", { class: "lab" }, h("b", {}, a), h("small", {}, b)), h("div", { class: "ctl" }, h("span", { class: "tf" }, c), h("span", { class: "stp" }, icon("down"), icon("down")))))), end: [btn("Use standard sizes"), btn("Done", "main")] },
  folders: { lit: 0, tall: 1, h: "Share folders with Karakos", p: "It can open only the folders in this list. You can change the list later, and Karakos can ask you for a folder when it needs one.",
    body: () => h("div", { class: "tbl" }, folder(recipes), folder(photos), macTools(false)), end: [btn("Back"), btn("Install", "main")] },
  "folders-empty": { lit: 0, tall: 1, h: "Share folders with Karakos", p: "It can open only the folders in this list. You can change the list later, and Karakos can ask you for a folder when it needs one.",
    body: () => h("div", { class: "tbl" }, h("div", { class: "none" }, h("b", {}, "No folders shared"), "That is fine to start with. Karakos keeps its own files in the virtual machine."), macTools(false)), end: [btn("Back"), btn("Install", "main")] },
  "folders-local": { lit: 0, tall: 1, h: "Your files, with Local Install", p: "Karakos runs as you, so there is no list of folders to keep. macOS guards these three itself and asks you once for each. Let it ask now, while you are here.",
    body: () => [chk(true, "Desktop"), chk(true, "Documents"), chk(false, "Downloads"), h("p", { class: "fine" }, "Everything else in your home folder is open to Karakos without a question.")], end: [btn("Back"), btn("Install", "main")] },
  progress: { lit: 2, busy: 1, h: "Installing Karakos", p: "Keep this Mac awake and online. When this part is done, your browser opens for the questions.", body: () => [bar(46), steps([["done", "Karakos files downloaded and checked"], ["done", "Virtual machine made, 2 folders shared"], ["now", "Installing the parts Karakos needs"]])], end: [h("span", { class: "more left" }, icon("next"), "Show details"), btn("Cancel")] },
  browser: { lit: 3, busy: 1, h: "Go on in your browser", p: "Setup is open there. Tell Karakos about yourself, sign in to Claude and connect Discord. This window waits for you.", body: () => h("p", { class: "wait" }, h("i", { class: "spin" }), "Waiting for setup to finish"), end: [btn("Open setup again", "main")] },
  done: { lit: 6, h: "Hearth is running", p: "It starts by itself when you log in. Find it in the menu bar at the top of the screen.", body: () => h("div", { class: "rows" }, h("div", { class: "r" }, h("div", { class: "lab" }, h("b", {}, "Answer from your phone"), h("small", {}, "Approve a folder with a passkey when you are not at this Mac.")), btn("Set up…"))), end: [btn("Close"), btn("Open dashboard", "main")] },
  request: { lit: 6, tall: 1, h: "Hearth asks for a folder", body: () => [why("Hearth", "I can look through it and pick the best school photos of each year."), kv([["Folder", "Family photos", h("span", { class: "tag" }, "~/Pictures")], ["Holds", "3,412 files, 18.6 GB"], ["Hearth may", pop(LOOK)]]),
      h("p", { class: "fine" }, "To add a folder, the virtual machine restarts. Karakos waits until Hearth has finished its current work.")], end: [btn("Refuse"), btn("Allow and restart", "main")] },
  choose: { lit: 6, tall: 1, h: "Hearth asks for a folder", body: () => [why("Hearth", "Where do you keep the invoices for the bakery? I would like to read them to total the year."), kv([["Folder", "Hearth does not know its name", btn("Choose…")], ["Hearth may", pop(LOOK)]]),
      h("p", { class: "fine" }, "Hearth cannot see the names of your folders, so it asks you to pick.")], end: [btn("Refuse"), btn("Allow and restart", "main off")] },
  restarting: { lit: 5, busy: 1, h: "Adding Family photos", p: "Hearth does not answer during the restart. Messages you send meanwhile wait for it.", body: () => steps([["done", "Hearth finished what it was doing"], ["now", "Restarting the virtual machine"]]), end: [btn("Close")] },
  manage: { lit: 6, tall: 1, h: "Shared folders", p: "Karakos can open only the folders in this list.", body: () => h("div", { class: "tbl" }, h("div", { class: "fr ask" }, FOLD(), h("div", { class: "lab" }, h("b", {}, "Hearth asks for Family photos"), h("small", {}, "4 minutes ago")), btn("Answer…")), folder(["Recipes", "~/Documents/Recipes", EDIT, "sel"]), macTools(true)), end: [btn("Close", "main")] },
  blocked: { alert: 1, h: "This folder cannot be shared", p: "It holds macOS's or Karakos's own files. With them, an agent could change its own limits. Choose a folder inside it instead.", end: [btn("Cancel"), btn("Choose another", "main")] },
  remove: { alert: 1, h: "Stop sharing Recipes?", p: "Hearth loses it now: the virtual machine restarts and its current work stops. Your files stay where they are. What Hearth already copied or remembers stays with Hearth.", end: [btn("Keep"), btn("Stop sharing", "danger")] },
  phone: { lit: 6, tall: 1, h: "Answer from another device", p: "A passkey proves it is you. For that, this Mac needs a web address with HTTPS.", body: () => [h("div", { class: "addr" }, h("span", { class: "tf" }, "https://approve.okafor-reyes.example"), btn("Check")), h("ul", {}, h("li", { class: "done" }, icon("check"), "The address reaches this Mac, and HTTPS works")), h("p", { class: "fine" }, "No address yet? The guide shows how to make one. Until then, answer in this app, also over screen sharing.")], end: [btn("Open the guide", "plain left"), btn("Cancel"), btn("Continue", "main")] },
  qr: { lit: 6, tall: 1, h: "Add a device", p: "The code works once, for 10 minutes. It shows only here, so the virtual machine cannot use it.", body: () => h("div", { class: "qr" }, code(), h("ol", {}, h("li", {}, "Point the camera of your phone at the code."), h("li", {}, "Open the page, then save the passkey."), h("li", {}, "On a computer, copy the link instead."))), end: [btn("Copy the link", "left"), btn("Cancel")] },
  uninstall: { lit: 6, h: "Uninstall Karakos?", p: "This deletes the virtual machine with its settings, memory and conversations. It cannot be undone. Your shared folders, your other files and your Discord messages stay.", body: () => h("label", {}, "Type karakos to confirm", h("span", { class: "tf wide" })), end: [btn("Cancel"), btn("Uninstall", "danger off")] },
};
const winTbl = (rows, side = true) => [h("div", { class: "tbl short" }, rows), side ? h("div", { class: "side" }, btn("Add folder…"), btn("Remove", "off"), h("small", {}, "“Look and change” includes deleting.")) : null];
const win = {
  welcome: { lit: 0, h: "Karakos is a household assistant of your own", p: "It is a small team of AI agents that lives on this PC and thinks with Claude.", tall: 1, body: () => what("win"), end: [btn("Continue", "main"), btn("Cancel")] },
  size: { lit: 0, tall: 1, h: "Karakos gets its own Virtual Machine", p: "It runs in your account, vera, apart from your files. It uses a part of Windows called WSL.", body: () => [h("div", { class: "rows" },
      h("div", { class: "r" }, h("div", { class: "lab" }, h("b", {}, "Memory"), h("small", {}, "Windows shares it as needed, up to half of this PC's 16 GB.")), btn("Set a limit…")),
      h("div", { class: "r" }, h("div", { class: "lab" }, h("b", {}, "Disk"), h("small", {}, "Up to 30 GB. 212 GB is free on C:.")), btn("Change…"))),
      chk(false, "Open the dashboard from other devices at home", "Changes a network setting for every Linux app on this PC. You see it before it is saved.")], end: [btn("Install it somewhere else…", "plain left"), btn("Continue", "main"), btn("Back")] },
  folders: { lit: 0, tall: 1, h: "Share folders with Karakos", p: "It can open only the folders in this list. You can change the list later, and Karakos can ask you for a folder when it needs one.", body: () => winTbl([folder(["Recipes", "C:\\Users\\vera\\Documents\\Recipes", EDIT]), folder(["Family photos", "C:\\Users\\vera\\Pictures\\Family photos", LOOK])]), end: [btn("Install", "main"), btn("Back")] },
  request: { lit: 6, tall: 1, h: "Hearth asks for a folder", body: () => [why("Hearth", "I can look through it and pick the best school photos of each year."), kv([["Folder", "Family photos", h("span", { class: "tag" }, "C:\\Users\\vera\\Pictures")], ["Holds", "3,412 files, 18.6 GB"], ["Hearth may", pop(LOOK)]]), h("p", { class: "fine" }, "Hearth can use the folder at once. Nothing restarts.")], end: [btn("Allow", "main"), btn("Refuse")] },
  manage: { lit: 6, tall: 1, h: "Shared folders", p: "Karakos can open only the folders in this list.", body: () => winTbl([folder(["Recipes", "C:\\Users\\vera\\Documents\\Recipes", EDIT]), folder(["Family photos", "C:\\Users\\vera\\Pictures\\Family photos", LOOK])]), end: [btn("Close", "main")] },
  done: { lit: 6, h: "Hearth is running", p: "It starts by itself when you sign in to Windows. Find it by the clock, at the right end of the taskbar.", body: () => h("div", { class: "rows kv" }, h("div", { class: "r" }, h("div", { class: "lab" }, h("b", {}, "Answer from your phone"), h("small", {}, "Approve a folder with a passkey when you are not at this PC.")), btn("Set up…"))), end: [btn("Open dashboard", "main"), btn("Close")] },
};
const menuOf = (quit) => ({
  asks: ["Hearth asks for a folder", ["Answer…"], null, "Open dashboard", "Shared folders…", "Answer from another device…", null, "Stop", "Uninstall…", quit],
  running: ["Hearth is running", ["Open dashboard"], "Shared folders…", "Answer from another device…", null, "Stop", "Uninstall…", quit],
  restarting: ["Restarting to add Family photos…", null, "Shared folders…", null, "Stop", "Uninstall…", quit],
});
function windowOf(k, d, os) {
  if (d.alert) return h("section", { class: `${os} alert wide`, id: `${os}-${k}` }, h("div", { class: "in" }, h("span", { class: "app" }, mark(6)), h("h2", {}, d.h), h("p", {}, d.p), h("div", { class: "end" }, d.end)));
  return h("section", { class: `${os} ${d.xl ? "xl" : d.tall ? "tall" : ""}`, id: `${os}-${k}` },
    os === "win" ? h("header", {}, h("span", { class: "app" }, mark(6)), "Karakos", h("s", { class: "min" }, "–"), h("s", {}, "×")) : h("span", { class: "lights" }, h("i"), h("i"), h("i")),
    h("div", { class: "band" }, mark(d.lit, d.busy), h("b", {}, "Karakos")),
    h("div", { class: "in" }, h("div", { class: "txt" }, h("h2", {}, d.h), d.p ? h("p", {}, d.p) : null, d.body && d.body()), h("div", { class: "end" }, d.end.some((e) => e.classList.contains("left")) ? null : h("span", { class: "gap" }), d.end)));
}
function menu(k, items, os) {
  const m = mark(6); m.classList.add("tray"); m.querySelectorAll(".ray").forEach((r, i) => { if (k === "restarting" || i % 3 !== 1) r.remove(); });
  const face = h("span", { class: "spot" }, m, k === "asks" ? h("i", { class: "bang ask" }, "?") : null);
  const list = h("div", { class: "list" }, items.map((x, i) => (x === null ? h("hr") : Array.isArray(x) ? h("span", { class: "strong" }, x[0]) : h("span", { class: i === 0 ? "status" : "" }, x))));
  return h("section", { class: `${os}menu`, id: `menu-${os}-${k}` }, os === "mac" ? [h("div", { class: "strip" }, face, h("span", {}, "Tue 9:41")), list] : [list, h("div", { class: "strip" }, face, h("span", {}, "9:41 AM"))]);
}
const cap = (t, el) => h("figure", {}, el, h("figcaption", {}, t));
const board = (id, title, kids) => h("div", { class: "board", id }, h("h1", {}, title), h("div", { class: "grid" }, kids));
const of = (set, os, keys) => keys.map((k) => cap(k, windowOf(k, set[k], os)));
document.body.append(
  board("b-mac-install", "Mac: installing", of(mac, "mac", ["welcome", "where", "size", "folders", "folders-empty", "folders-local", "progress", "browser", "done"])),
  board("b-mac-folders", "Mac: folders, after the installation", of(mac, "mac", ["request", "choose", "restarting", "manage", "phone", "qr", "uninstall", "blocked", "remove"])),
  board("b-win", "Windows: what is new", of(win, "win", Object.keys(win))),
  board("b-menus", "Menu bar and tray", [...Object.entries(menuOf("Quit menu bar icon")).map(([k, d]) => cap(`mac ${k}`, menu(k, d, "mac"))), ...Object.entries(menuOf("Close this icon")).filter(([k]) => k !== "restarting").map(([k, d]) => cap(`windows ${k}`, menu(k, d, "win")))]));
document.body.dataset.ready = "1";
