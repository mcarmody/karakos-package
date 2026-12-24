// The page Google returns to. The server redirects here after it has handled
// the callback: google.html?result=ok or google.html?result=failed.
// It needs no cookie: the visit starts at Google, so a Strict cookie is not sent.
import { h, icon } from "./dom.js";

const ok = new URLSearchParams(location.search).get("result") === "ok";
document.getElementById("page").replaceChildren(
  h("div", { class: `notice-mark ${ok ? "is-ok" : "is-bad"}` }, icon(ok ? "check" : "alert")),
  h("h1", {}, ok ? "Google Calendar is connected" : "Google Calendar was not connected"),
  h("p", {}, ok
    ? "Close this tab and go back to the setup tab. It has already moved on."
    : "Close this tab, go back to the setup tab and choose Sign in with Google again."),
);
