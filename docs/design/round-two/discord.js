// The checklist card and the folder request in Discord. ?p=compare|states|folders|phone
import { h, s, mark } from "./vendor/dom.js";
const p = new URLSearchParams(location.search).get("p") || "compare";
const OUT = () => s("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, s("path", { d: "M14 5h5v5M19 5l-8 8M17 14v5H5V7h5" }));
const b = (t, c = "") => h("button", { type: "button", class: `b ${c}` }, t, c.includes("link") ? OUT() : null);
const sub = (t) => h("p", { class: "sub" }, t);
const it = (g, t, x, now) => h("p", {}, `${g} `, now ? h("b", {}, t) : t, x ? [" · ", h("em", {}, x)] : null);
const done = (t, x) => it("☑", t, x), now = (t, x) => h("div", {}, it("▸", t, null, 1), x ? sub(x) : null), todo = (t) => it("☐", t), bad = (t, x) => it("✖", t, x);
const HR = () => h("hr", {});
const A = { work: "#f9e0af", ask: "#5865f2", ok: "#4fae6a", stop: "#f38ba8", off: "#6d6f78" };
const v2 = (a, ...k) => h("section", { class: "v2", style: `--a:${A[a]}` }, k);
const msg = (who, time, ...k) => h("article", { class: "msg" }, h("span", { class: `av ${who === "Hearth" ? "h" : ""}` }, who === "Hearth" ? mark(6) : who[0]), h("div", {}, h("div", { class: "who" }, h("b", {}, who), who === "Hearth" ? h("i", {}, "APP") : null, h("time", {}, time)), k));
const list = (...k) => h("div", { class: "list" }, k);
const head = (t, x) => h("div", {}, h("h3", {}, t), sub(x));
const C = {
  work: () => v2("work", head("Plan the week's dinners", "Working, 1 of 3 done"), HR(), list(done("Read the recipes folder", "40 s"), now("Pick dinners without nuts", "Reading lemon-chicken.md"), todo("Write the shopping list")), HR(), sub("Started 2 minutes ago"), h("div", { class: "row" }, b("Stop"))),
  bare: () => v2("work", head("Working", "11 steps so far"), h("p", {}, "Searching the web for “tomato leaf curl”"), sub("Started a minute ago"), h("div", { class: "row" }, b("Stop"))),
  wait: () => v2("ask", head("Plan the week's dinners", "Waiting for your answer, 2 of 4 done"), HR(), list(done("Read the recipes folder", "40 s"), done("Pick dinners without nuts", "2 min"), now("Choose a day for the fish"), todo("Write the shopping list")), HR(), h("p", { class: "q" }, "Is Nana Bea coming on Friday or on Sunday?"), sub("Asked a minute ago")),
  ok: () => v2("ok", head("Done: Plan the week's dinners", "3 of 3 done, 4 min"), HR(), list(done("Read the recipes folder", "40 s"), done("Pick dinners without nuts", "2 min"), done("Write the shopping list", "1 min"))),
  part: () => v2("work", head("Finished with one item open", "2 of 3 done, 6 min"), HR(), list(done("Read the recipes folder", "40 s"), done("Pick dinners without nuts", "2 min"), bad("Write the shopping list", "the family list did not answer"))),
  stop: () => v2("stop", head("Stopped: Plan the week's dinners", "Maya stopped it, 1 of 3 done"), HR(), list(done("Read the recipes folder", "40 s"), todo("Pick dinners without nuts"), todo("Write the shopping list"))),
  long: () => v2("work", head("Move the bakery website", "Working, 9 of 18 done"), HR(), list(sub("7 done before these"), done("Copy the opening hours", "20 s"), done("Copy the bread pages", "3 min"), now("Check the photos", "Opening rye-loaf.jpg"), todo("Set up the order form"), todo("Test the order form"), todo("Copy the allergy notes"), sub("6 more after these")), HR(), sub("Started 14 minutes ago"), h("div", { class: "row" }, b("Stop"))),
  fask: () => v2("ask", head("Hearth asks for a folder", "Family photos, on Maya's Mac mini. Look only."), h("p", { class: "q" }, "I can look through it and pick the best school photos of each year."), h("div", { class: "row" }, b("Answer with passkey", "link")), sub("The request ends in 24 hours")),
  fhere: () => v2("ask", head("Hearth asks for a folder", "Family photos, on Maya's Mac mini. Look only."), h("p", { class: "q" }, "I can look through it and pick the best school photos of each year."), sub("To answer, open Karakos on the Mac mini. The request ends in 24 hours.")),
  fok: () => v2("ok", head("Hearth has the folder", "Family photos, look only. Maya allowed it today at 5:54 pm.")),
  fno: () => v2("off", head("Folder refused", "Family photos. Maya refused it today at 5:54 pm.")),
  fold: () => v2("off", head("The folder request ended", "Family photos. Nobody answered in 24 hours. Ask Hearth again if you still want this.")),
};
const say = (t) => h("p", {}, t);
const cap = (t, x, ...k) => h("section", {}, h("p", { class: "cap" }, t, h("span", {}, x)), k);
const hearth = (k, t) => msg("Hearth", "5:40 pm", t ? say(t) : null, C[k]());
const OLD = ["⚙ Read — recipes/", "⚙ Bash — ls recipes | wc -l", "⚙ Read — recipes/lemon-chicken.md", "⚙ Read — recipes/lentil-soup.md", "⚙ Grep — nuts", "⚙ Read — recipes/fish-rice.md", "⚙ Bash — sort -u needs.txt", "⚙ Write — shopping-list.md"];
const ask = () => msg("Maya", "5:40 pm", say("Plan three dinners for this week, no nuts. Use what is in the recipes folder."));
const boards = {
  compare: () => h("div", { class: "board c2" }, cap("Today", "Up to 12 lines for each turn, in the way of the answer", ask(), msg("Hearth", "5:40 pm", OLD.map((t) => h("p", { class: "line" }, t))), msg("Hearth", "5:44 pm", say("Monday lemon chicken, Wednesday lentil soup, Friday fish with rice. The shopping list is in the family list."))),
    cap("Round two", "One message, edited in place, then the answer", ask(), hearth("ok"), msg("Hearth", "5:44 pm", say("Monday lemon chicken, Wednesday lentil soup, Friday fish with rice. The shopping list is in the family list.")))),
  states: () => h("div", { class: "board c2" }, cap("Working", "Hearth made a list", hearth("work")), cap("Working, no list", "Short jobs. The last step only", hearth("bare")), cap("Waiting for you", "The question also comes as a normal message, so it notifies", hearth("wait")), cap("Done", "Stays in the channel as the record", hearth("ok")), cap("Finished with an item open", "Never shown as done", hearth("part")), cap("Stopped", "By the button, or by /interrupt", hearth("stop")), cap("A long list", "Two done, the current one, three to come", hearth("long"))),
  folders: () => h("div", { class: "board c2" }, cap("Asks, from anywhere", "The button opens the page that the Karakos app serves", hearth("fask")), cap("Asks, no address set up", "Answer at the computer, or through screen sharing", hearth("fhere")), cap("Allowed", "The same message, edited", hearth("fok")), cap("Refused", "Hearth is told, and does not ask again for a week", hearth("fno")), cap("No answer", "", hearth("fold"))),
  phone: () => h("div", { class: "board" }, ask(), hearth("work"), hearth("fask")),
};
if (p === "phone") document.body.classList.add("phone");
document.getElementById("app").append(boards[p]()); document.body.dataset.ready = "1";
