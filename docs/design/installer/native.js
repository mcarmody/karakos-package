// The Mac and Windows app windows, state by state. The words here are the copy;
// APP-WINDOWS.md repeats each of them, and render.py fails when the two differ.
import { h, icon, mark } from "../../../wizard/js/dom.js";

const steps = [["done", "Karakos files downloaded and checked"], ["done", "Private Linux machine made"], ["now", "Installing the parts Karakos needs"]];
const mac = {
  size: { h: "Install Karakos on this Mac", p: "Karakos runs in a private Linux machine of its own, apart from your files. Choose how much of this Mac it may use.",
    rows: [["Memory", "slider", 4, 3, 12, "4 GB", "This Mac has 16 GB. More memory lets more agents work at once."], ["Disk", "step", "30 GB", "212 GB is free. It takes this space only as it fills."], ["Processors", "step", "2", "This Mac has 8."],
      ["Reach Karakos from other devices at home", "check", false, "Other devices on your network can open the dashboard. They still need its password."]], main: "Install" },
  progress: { h: "Installing Karakos", p: "Keep this Mac awake and online. When this part is done, your browser opens for the questions.", bar: 46, steps, more: "Show details", other: "Cancel" },
  cancel: { h: "Stop installing?", p: "What is already downloaded stays, so the next try starts from here.", alert: ["Keep installing", "Stop"] },
  browser: { h: "Go on in your browser", p: "Setup is open in your browser. Give Karakos a name, sign in to Claude and connect Discord there. This window waits for you.", wait: "Waiting for setup to finish", main: "Open setup again" },
  done: { h: "Karakos is running", p: "It starts by itself when you log in. Find it in the menu bar at the top of the screen.", main: "Open dashboard", other: "Close" },
  failed: { h: "The installation stopped", p: "The Ubuntu download did not finish. Check the internet connection, then try again. Finished steps are kept.", note: "download: connection closed after 212 MB of 598 MB", main: "Try again", other: "Copy details" },
  unsupported: { h: "This Mac cannot run Karakos", p: "Karakos needs macOS 13 or later. This Mac has macOS 12.7. Update macOS in System Settings, then open Karakos again.", main: "Open System Settings", other: "Quit" },
  uninstall: { h: "Uninstall Karakos?", p: "This deletes the Karakos machine with its settings, its memory and its conversations. It cannot be undone. Your Discord messages and your other files stay.", confirm: "Type karakos to confirm", main: "Uninstall", danger: true, other: "Cancel" },
  removing: { h: "Uninstalling Karakos", p: "This takes a minute. Keep this window open.", bar: null, wait: "Deleting the Karakos machine" },
  gone: { h: "Karakos is uninstalled", p: "You can now move the Karakos app to the Trash. The bot still exists in Discord; delete it on the Discord developer page if you no longer want it.", main: "Quit" },
};
const win = {
  size: { h: "Install Karakos on this PC", p: "Karakos runs in a private Linux machine of its own, apart from your files. It uses a part of Windows called WSL.",
    rows: [["Memory", "radio", ["Let Windows share memory as needed (recommended)", "Set a limit"], "Without a limit, Windows gives Linux up to half of this PC's 16 GB."], ["Disk", "num", "30", "GB", "212 GB is free on C:."],
      ["Reach Karakos from other devices at home", "check", false, "Changes a network setting for every Linux app on this PC. You see it before it is saved."]], main: "Install", other: "Cancel" },
  limit: { h: "Install Karakos on this PC", p: "Karakos runs in a private Linux machine of its own, apart from your files. It uses a part of Windows called WSL.",
    rows: [["Memory", "radio", ["Let Windows share memory as needed (recommended)", "Set a limit"], "The limit counts for every Linux app on this PC. You see the change before it is saved.", ["6", "GB of memory", "2", "processors"]], ["Disk", "num", "30", "GB", "212 GB is free on C:."],
      ["Reach Karakos from other devices at home", "check", false, "Changes a network setting for every Linux app on this PC. You see it before it is saved."]], main: "Install", other: "Cancel" },
  wslconfig: { h: "Change a setting for all Linux apps?", p: "Windows keeps one limit for every Linux app on this PC, not one for each. Karakos will add these lines to the file .wslconfig and keep a copy of the old file.",
    code: "[wsl2]\nmemory=6GB\nprocessors=2", tail: "The change starts the next time Linux restarts.", main: "Change it", other: "Leave it as it is" },
  admin: { h: "Windows needs a part it does not have yet", p: "Karakos will turn on WSL, which comes from Microsoft. Windows asks for permission first. After this, the PC may need a restart.", main: "Continue", shield: true, other: "Cancel" },
  progress: { h: "Installing Karakos", p: "Keep this PC awake and online. When this part is done, your browser opens for the questions.", bar: 46, steps, more: "Show details", other: "Cancel" },
  restart: { h: "Restart this PC to go on", p: "WSL is installed and needs one restart. Save your work first. After you sign in again, this window opens by itself and goes on from here.", main: "Restart now", other: "Later" },
  resumed: { h: "Welcome back", p: "The restart is done. Karakos goes on where it stopped.", bar: 12, steps: [["done", "WSL is ready"], ["now", "Downloading Ubuntu"]], more: "Show details", other: "Cancel" },
  cancel: { h: "Stop installing?", p: "What is already downloaded stays, so the next try starts from here.", alert: ["Keep installing", "Stop"] },
  browser: { h: "Go on in your browser", p: "Setup is open in your browser. Give Karakos a name, sign in to Claude and connect Discord there. This window waits for you.", wait: "Waiting for setup to finish", main: "Open setup again" },
  done: { h: "Karakos is running", p: "It starts by itself when you sign in to Windows. Find it by the clock, at the right end of the taskbar.", main: "Open dashboard", other: "Close" },
  failed: { h: "The installation stopped", p: "The Ubuntu download did not finish. Check the internet connection, then try again. Finished steps are kept.", note: "download: connection closed after 212 MB of 598 MB", main: "Try again", other: "Copy details" },
  unsupported: { h: "This PC cannot run Karakos yet", p: "Virtualization is turned off in this PC's firmware settings. The PC maker's support page says how to turn it on. Then open KarakosSetup again.", main: "Open Microsoft's guide", other: "Close" },
  taken: { h: "Another Linux machine is called karakos", p: "This installer did not make it, so nothing was changed. Karakos needs that name. If you no longer need the other machine, remove it, then open KarakosSetup again.", main: "Close" },
  uninstall: { h: "Uninstall Karakos?", p: "This deletes the Karakos machine with its settings, its memory and its conversations. It cannot be undone. WSL, your Discord messages and your other files stay.", confirm: "Type karakos to confirm", main: "Uninstall", danger: true, other: "Cancel" },
  removing: { h: "Uninstalling Karakos", p: "This takes a minute. Keep this window open.", bar: null, wait: "Deleting the Karakos machine" },
  gone: { h: "Karakos is uninstalled", p: "You can now delete KarakosSetup.exe. The bot still exists in Discord; delete it on the Discord developer page if you no longer want it.", main: "Close" },
};
const menus = (quit, login) => ({
  running: ["Karakos is running", ["Open dashboard"], null, "Stop", null, "Uninstall…", quit],
  stopped: ["Karakos is stopped", null, "Start", null, "Uninstall…", quit],
  starting: ["Karakos is starting…", null, "Stop", null, "Uninstall…", quit],
  setup: ["Setup is not finished", ["Open setup"], null, "Stop", null, "Uninstall…", quit],
  trouble: ["Karakos is not answering", ["Try again"], null, "Stop", null, "Uninstall…", quit],
});
export const copy = { mac, win, menuMac: menus("Quit menu bar icon"), menuWin: menus("Close this icon") };

const lit = (k) => ({ size: 0, admin: 0, wslconfig: 0, done: 6, uninstall: 6, browser: 3, restart: 1, resumed: 1, progress: 2, cancel: 2, failed: 2 }[k] ?? 0);
const busy = (k) => ["progress", "resumed", "browser"].includes(k);
const btn = (t, cls = "", pre) => h("span", { class: `b ${cls}` }, pre, t);

function row(r, os) {
  const [name, kind, ...x] = r;
  const lab = (help) => h("div", { class: "lab" }, h("b", {}, name), h("small", {}, help));
  if (kind === "slider") {
    const s = h("div", { class: "slider" }, h("i"), h("u")); const at = `${((x[0] - x[1]) / (x[2] - x[1])) * 100}%`;
    s.children[0].style.width = at; s.children[1].style.left = at;
    return h("div", { class: "r" }, lab(x[4]), h("div", { class: "ctl" }, s, h("b", { class: "val" }, x[3])));
  }
  if (kind === "step") return h("div", { class: "r" }, lab(x[1]), h("div", { class: "ctl" }, h("span", { class: "tf" }, x[0]), h("span", { class: "stp" }, icon("down"), icon("down"))));
  if (kind === "num") return h("div", { class: "r" }, lab(x[2]), h("div", { class: "ctl" }, h("span", { class: "tf" }, x[0], h("span", { class: "stp" }, icon("down"), icon("down"))), x[1]));
  if (kind === "radio") return h("div", { class: "r col" }, h("b", {}, name), x[0].map((t, i) => h("span", { class: `rad ${i === (x[2] ? 1 : 0) ? "on" : ""}` }, h("i"), t)),
    x[2] ? h("span", { class: "sub" }, h("span", { class: "tf" }, x[2][0], h("span", { class: "stp" }, icon("down"), icon("down"))), x[2][1], h("span", { class: "tf" }, x[2][2], h("span", { class: "stp" }, icon("down"), icon("down"))), x[2][3]) : null, h("small", {}, x[1]));
  return h("div", { class: `r ${os === "win" ? "chk" : ""}` }, os === "win" ? h("i", { class: "box" }) : null, lab(x[1]), os === "mac" ? h("i", { class: "sw" }) : null);
}

function body(k, d, os) {
  const bar = d.bar === undefined || d.bar === null ? null : h("div", { class: "bar" }, h("i"));
  if (bar) bar.firstChild.style.width = `${d.bar}%`;
  return [h("div", { class: "txt" }, h("h2", {}, d.h), h("p", {}, d.p),
    d.rows ? h("div", { class: "rows" }, d.rows.map((r) => row(r, os))) : null, bar,
    d.steps ? h("ul", {}, d.steps.map(([s, t]) => h("li", { class: s }, s === "done" ? icon("check") : h("i", { class: "spin" }), t))) : null,
    d.wait ? h("p", { class: "wait" }, h("i", { class: "spin" }), d.wait) : null,
    d.code ? [h("pre", {}, d.code), h("p", {}, d.tail)] : null, d.note ? h("pre", {}, d.note) : null,
    d.confirm ? h("label", {}, d.confirm, h("span", { class: "tf wide" })) : null),
  h("div", { class: "end" }, d.more ? h("span", { class: "more" }, icon("next"), d.more) : null, h("span", { class: "gap" }), ...(os === "mac" ? [d.other && btn(d.other), d.main && btn(d.main, `main ${d.danger ? "danger off" : ""}`)] : [d.main && btn(d.main, `main ${d.danger ? "off" : ""}`, d.shield ? h("i", { class: "shield" }) : null), d.other && btn(d.other)]).filter(Boolean))];
}
function windowOf(k, d, os) {
  if (d.alert) return h("section", { class: `${os} alert`, id: `${os}-${k}` }, os === "win" ? h("header", {}, "Karakos", h("s", {}, "×")) : null,
    h("div", { class: "in" }, os === "mac" ? h("span", { class: "app" }, mark(6)) : null, h("h2", {}, d.h), h("p", {}, d.p), h("div", { class: "end" }, os === "mac" ? [btn(d.alert[1]), btn(d.alert[0], "main")] : [h("span", { class: "gap" }), btn(d.alert[0], "main"), btn(d.alert[1])])));
  return h("section", { class: `${os} ${d.rows ? "tall" : ""}`, id: `${os}-${k}` },
    os === "win" ? h("header", {}, h("span", { class: "app" }, mark(6)), "Karakos", h("s", { class: "min" }, "–"), h("s", {}, "×")) : h("span", { class: "lights" }, h("i"), h("i"), h("i")),
    h("div", { class: "band" }, mark(lit(k), busy(k)), h("b", {}, "Karakos")), h("div", { class: "in" }, body(k, d, os)));
}
function tray(state) {
  // At 16 px only the two long rays stay crisp. They are there when Karakos runs.
  const m = mark(6); m.classList.add("tray", state); m.querySelectorAll(".ray").forEach((r, i) => { if (state !== "running" || i % 3 !== 1) r.remove(); });
  return m;
}
function menu(k, items, os) {
  const face = h("span", { class: `spot ${k}` }, tray(k), k === "trouble" ? h("i", { class: "bang" }, "!") : null);
  const list = h("div", { class: "list" }, items.map((x, i) => (x === null ? h("hr") : Array.isArray(x) ? h("span", { class: "strong" }, x[0]) : h("span", { class: i === 0 ? "status" : "" }, x))));
  return h("section", { class: `${os}menu`, id: `menu-${os}-${k}` }, os === "mac" ? [h("div", { class: "strip" }, face, h("span", {}, "Tue 9:41")), list] : [list, h("div", { class: "strip" }, face, h("span", {}, "9:41 AM"))]);
}
const board = (title, kids) => h("div", { class: "board" }, h("h1", {}, title), h("div", { class: "grid" }, kids));
const cap = (t, el) => h("figure", {}, el, h("figcaption", {}, t));
document.body.append(
  board("Mac: Karakos.app", Object.entries(mac).map(([k, d]) => cap(k, windowOf(k, d, "mac")))),
  board("Windows: KarakosSetup.exe", Object.entries(win).map(([k, d]) => cap(k, windowOf(k, d, "win")))),
  board("Mac: menu bar", Object.entries(copy.menuMac).map(([k, d]) => cap(k, menu(k, d, "mac")))),
  board("Windows: tray", Object.entries(copy.menuWin).map(([k, d]) => cap(k, menu(k, d, "win")))));
window.copy = copy;
