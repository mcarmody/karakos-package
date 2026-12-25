# Secrets: the paste-only drop box

Passwords, API keys and client secrets should not be typed into chat. The
dashboard has a page that takes them instead: **Settings, then Secrets**
(`/settings/secrets`).

The page saves a value and never shows it again. It lists names, the time each
was last written and your optional note.

| Field | Rules |
|---|---|
| Name | Lowercase letters, digits, `.`, `_`, `-`. 2 to 64 characters, starting with a letter or digit |
| Value | Up to 16 KiB. The field is a single line |
| Note | Optional, up to 200 characters. It is not secret: do not put the value in it |

Saving a name that exists needs the overwrite box ticked. Only an account with
unrestricted access can use the page (see `DASHBOARD_PERMISSIONS`).

## Where things are stored

| Path | Holds | Mode |
|---|---|---|
| `config/secrets/<name>` | the value, one file per secret | folder 0700, files 0600 |
| `data/dropbox/index.json` | names, times, who saved them, notes | 0600 |
| `data/dropbox/audit.log` | one line per write: time, name, user, action | 0600 |

`SECRETS_DIR` and `DROPBOX_DIR` in `config/.env` move them. Both default folders
are ignored by git and left out of the Docker image. Migrator backups copy
`config/`, so they hold the secrets too: keep a backup as safe as the original.
The two `logins-` names belong to [Website logins](#website-logins) and the page
refuses them.

## Sending someone a link

`/settings/secrets?name=<name>` opens the page with the name filled in. It never
carries a value. An agent that needs a credential sends its owner that link, for
example:

```
http://localhost:3000/settings/secrets?name=gog-keyring-password
```

Use your own dashboard address and port. A signed-out visitor is asked to sign in
first and then lands on the same link.

## Giving a secret to an agent

In `config/agents.yaml`, an agent's `env:` can name a secret:

```yaml
agents:
  main:
    env:
      GOG_KEYRING_PASSWORD: ${secret:gog-keyring-password}
```

The value is read when the agent's process starts, with one trailing newline
removed. After saving a new value, or after editing `config/agents.yaml`, reload
the agent (`/reload` in Discord).

If the secret is missing, the agent still starts, without that variable, and
`logs/agent-server.log` has a warning naming it. The same happens for a name that
does not follow the rules above, a link that points out of the folder, or a file
that is not text or is over 64 KiB.

## Using a secret as a file

Some programs want a path. Save the value under the file name the program
expects, such as `client_secret.json`, and pass the path:

```
config/secrets/client_secret.json
```

In the Docker install that is `/workspace/config/secrets/client_secret.json`.

The page's value field drops line breaks. That does no harm to JSON. For a file
where line breaks matter, such as a PEM key, copy it into the folder yourself and
run `chmod 600` on it.

## What this protects, and what it does not

This keeps values out of chat, out of the page and out of the logs. Agents are
also refused when they try to read the files directly: the deny rules in
`config/claude-settings.json` cover the Read and Edit tools and common shell
commands, and the Bash safety hook blocks commands that would print one. Passing
the path to a program stays allowed. The deny rules cover the default folder
only, not a `SECRETS_DIR` elsewhere.

**It is not a wall.** Agents run as the same system user as the dashboard. A
process running as that user can read the files, and an agent can see the
variables in its own environment. Do not store anything here that an agent on
this machine must never be able to obtain.

## Website logins

**Logins** in the dashboard (`/logins`, linked from Settings and More) keeps
usernames and passwords for websites, so that an agent can have a saved login
filled into a sign-in page without the password passing through chat. Only an
account with unrestricted access can use it. Each account sees its own logins and
the shared ones. With one account there is no owner to pick.

### Where things are stored

| Path | Holds | Mode |
|---|---|---|
| `data/logins.db` | sites, usernames and the use history in the clear; passwords and notes encrypted | 0600 |
| `config/secrets/logins-key` | the 32-byte key that opens them (AES-256-GCM) | 0600 |
| `config/secrets/logins-release-token` | the token a filling client presents | 0600 |
| `data/dashboard-passkeys.json` | registered passkeys (public keys only) | 0600 |

The key and the token are made the first time Logins is used. The Secrets page
refuses both names, and `${secret:...}` in `config/agents.yaml` will not read
them. `LOGINS_DB_PATH`, `LOGINS_KEY_PATH` and `LOGINS_RELEASE_TOKEN_PATH` move
the three files. Keep the key out of `data/`.

### Keep a copy of the key

**Without the key the saved passwords cannot be recovered.** The nightly database
backup (`bin/backup-databases.py`) copies `data/logins.db` and, on purpose, not
the key: a stolen backup alone opens nothing. Copy `config/secrets/logins-key`
once to somewhere else, such as a password manager or an offline drive, and not
next to the database backups. It is a binary file; `base64` turns it into text
and `base64 -d` turns it back.

Once a password has been saved, a missing key is never replaced by a new one:
the dashboard reports that the key is unavailable until you put the file back.

Migrator backups are different: they copy both `data/` and `config/`, so each one
holds the database and its key together. Treat such a backup as you would the
passwords themselves.

### How a password gets out

- **Show**, on a login's page, after a fresh passkey check. Ten an hour per login.
- **A filling client on the same machine** (in Docker, inside the container) posts
  to `/api/logins/release` on `127.0.0.1:<DASHBOARD_PORT>` with the release token.
  The page it is filling must be on the login's own address. Ten releases an hour
  per site. A request that came through a proxy or from another host is refused.

Every use and every refusal is recorded on the login before anything is sent. A
login that the site rejects or locks is paused until you update it.

"Try the saved login" appears only when a browser service answers at
`LOGINS_BROWSER_URL` (default `http://127.0.0.1:3030`). This release does not
include that service.

### Passkeys

Show needs a passkey, and a passkey can also sign you in. Register one at
`/passkeys` (Settings, then Passkeys). Browsers allow passkeys over HTTPS or on
`http://localhost` only. To use them on your own address, set in `config/.env`:

```bash
PASSKEY_RP_ID=dash.example.com
PASSKEY_ORIGINS=https://dash.example.com
```

`PASSKEY_ORIGINS` may be left out when it is `https://<PASSKEY_RP_ID>`. Changing
`PASSKEY_RP_ID` makes every registered passkey unusable. Password sign-in works
as before.

### When an agent needs a login

An agent that finds no usable login runs `bin/login-ask.py post`, which puts a
"password needed" ask ([ASKS.md](ASKS.md)) in the channel and a row under **Needs
you** on the Logins page. `bin/login-ask.py resolve` closes it. Set
`DASHBOARD_PUBLIC_URL` to the dashboard's `https://` address and the ask's buttons
link to the right page.

### What this protects, and what it does not

A guard (`system/hooks/block-logins-read.py`) refuses an agent's attempt to read
the database, the key or the release token with a file tool or a shell command.
It is a guard, not a wall: agents run as the same system user as the dashboard,
and a command that builds a file name while it runs gets past it. The encryption
protects a copy of the database that travels without its key, not the machine.

## Putting the dashboard on the web

To reach the page from a phone away from home, publish the dashboard behind its
own login over HTTPS. [REMOTE_ACCESS.md](REMOTE_ACCESS.md) walks through it with
nginx. For this page, what matters is:

- Keep `DASHBOARD_BIND=127.0.0.1`, so the plain HTTP port is reachable only from
  the machine itself.
- The proxy must pass the public host name on (`proxy_set_header Host $host;` in
  nginx), or saving fails with "Bad origin".
- Set `KARAKOS_COOKIE_SECURE=1`, so the session cookie is only sent over HTTPS.
- Use a long, unique `DASHBOARD_PASSWORD`. Anyone who signs in can overwrite
  secrets and talk to your agents.
