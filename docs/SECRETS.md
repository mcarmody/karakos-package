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

## Putting the dashboard on the web

To reach the page from a phone away from home, publish the dashboard behind its
own login, over HTTPS:

1. Keep `DASHBOARD_BIND=127.0.0.1` in `config/.env`, so the plain HTTP port is
   reachable only from the machine itself.
2. Put an HTTPS reverse proxy or tunnel on the same machine in front of it. It
   must pass the public host name on, as `Host` or `X-Forwarded-Host`, or saving
   fails with "Bad origin".
3. Set `KARAKOS_COOKIE_SECURE=1`, so the session cookie is only sent over HTTPS.
4. Use a long, unique `DASHBOARD_PASSWORD`. Anyone who signs in can overwrite
   secrets and talk to your agents.

Restart after changing `config/.env` (`make down && make up`).
