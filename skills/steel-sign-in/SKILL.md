---
name: steel-sign-in
description: Get signed in to a site in the house browser (Steel) with a saved login, without ever handling the password
---

Use this when an errand in the house browser reaches a sign-in page, or when the browser
needs a restart. The browser is optional and off by default: see docs/SECRETS.md,
"Letting an agent sign in".

## The browser

Drive Steel with a browser tool that connects over CDP (the setup is in docs/SECRETS.md):
`ws://steel:3000/` in Docker, `ws://127.0.0.1:3300/` on a native install. The sign-in
service listens on `http://127.0.0.1:3030`.

## Saved logins first

Use the saved login before anything else. The dashboard holds it, the service types it into
Steel's tab, and you never see the password.

1. When an errand reaches a sign-in page, open that page in Steel's tab yourself. Then call
   the fill route with a JSON body from a quoted heredoc on stdin:

   ```bash
   curl -s -X POST http://127.0.0.1:3030/relay/fill -H 'content-type: application/json' --data-binary @- <<'EOF'
   {"site_key": "example-com", "errand_id": "order-1", "errand_title": "Order printer paper",
    "requester": "main", "for_principal": "admin"}
   EOF
   ```

   - `site_key` is the lowercase host with no `www.` and the dots turned into dashes
     (`amazon-com` for `www.amazon.com`).
   - `errand_title` says what the errand is, in words. It is shown in the login's activity.
   - `requester` is your agent name.
   - `for_principal` is the dashboard account the errand is for (`admin` unless the owner
     chose another name).

2. Read only the `state` in the answer.

   | `state` | What to do |
   |---|---|
   | `signed_in` | Carry on. |
   | `no_login`, `rejected`, `locked` | Run `bin/login-ask.py post` (below), then wait for the answer. |
   | `needs_code` | Ask the person for the code. On Amazon, send `{"code": "..."}` to `POST http://127.0.0.1:3030/relay/code` and read the result from `GET http://127.0.0.1:3030/relay/status`. On another site, type it into the page yourself. |
   | `timeout` | Retry once after about two minutes. A second miss goes in the errand report. |
   | `form_not_found` | The page has a form the service does not understand. Say so in the errand report and ask nobody for a password. |
   | `unconfirmed` | Look at the landing page yourself. |
   | `paused` | Do not call again. Say the same sentence as for the state that paused it. |
   | `wrong_site` | Your tab was not the login's site. Fix the tab and ask nobody. |
   | `not_for_agents` | Stop the errand and say so. |
   | `rate_limited`, `browser_busy` | Wait and retry later. Nobody is asked. |

   `bin/login-ask.py post --state <state> --site-key <key> --site-name <name> --sign-in-url <url>
   --for <account> --errand-id <id> --errand-title <title> --requester <your agent name>`, plus
   `--login-id` and `--site-message` when the answer gave them. It posts the ask and lists it
   under Logins in the dashboard.

3. Never say only "Sign-in failed": say which state, for which site. Never read, print or ask
   for a password, in chat or anywhere else. A stored login never authorises spending;
   payments keep their own approval.

## Rules

- Say what you need from the person once. To change the request, withdraw the old one first,
  then give a single action.
- Once signed in, never reload that tab, navigate it to a URL or reopen it until the errand
  is done. Open any other site in a new tab. Move by clicking inside the page. If a reload
  seems needed, ask first.
- Do every step before and after the sign-in yourself.

## Diagnosing or restarting Steel

A repro or test never targets a person's real site or session: use `about:blank`, a local
fixture or a site with no login. Before restarting the browser container, read
`GET /v1/sessions` on the browser (`http://steel:3000` in Docker, `http://127.0.0.1:3300` on a
native install) and restart only if no session is `live`. If one is, or the read fails or
comes back empty, wait or ask the person.

On a native install: `bin/karakos browser status`, `stop` and `start`. In Docker the person
restarts it on the host: you cannot from inside.
