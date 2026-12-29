# Running Karakos natively (no Docker)

For a dedicated host (a mini PC, a WSL distro) where the machine is already the
boundary. Docker stays the default.

## Install

```bash
bash install.sh --native
```

This clones the release, runs the same wizard as the Docker path (`./setup.sh --native`,
which skips the Docker checks) and then `bin/native-install.sh`, which needs Python 3.11 or 3.12
(not 3.13 yet), git, node and npm, the Claude CLI and a systemd user session. It creates
`.venv`, builds the dashboard, runs `bin/native-bootstrap.sh` (the setup the container's
entrypoint also runs, through the same script: schema stamp, data and inbox directories, hooks, slash commands),
writes the units, enables linger and starts `karakos.target`. Re-running is safe.
`--skip-dashboard` and `--no-start` are available on `bin/native-install.sh`.

A host whose default `python3` is 3.13 (for example Debian 13) needs a separate 3.12 interpreter: install one with pyenv, uv or your distribution, then run `bin/native-install.sh`. It takes `python3.12` or `python3.11` from `PATH` when `python3` is another version; for one that is not on `PATH`, set `KARAKOS_PYTHON=/path/to/python3.12`. The installer stops before creating `.venv` when the interpreter is outside 3.11 to 3.12.

## Upgrade

```bash
make upgrade-native                       # fast-forward the current branch
KARAKOS_REF=v2.5.0 make upgrade-native    # or a tag
```

A tag leaves the checkout on a detached HEAD. That is expected: the next plain `make upgrade-native`
refuses to fast-forward a detached checkout, so pass `KARAKOS_REF=<branch>` (for example `main`) to
return to a branch.

`bin/native-upgrade.sh` stops if tracked files have local changes, moves the checkout,
refreshes the venv and dashboard, re-runs the bootstrap and restarts the units.
Schema changes still go through `karakos migrate`; the bootstrap refuses data that needs it.

## What runs

`install.sh --native` does this for you. The same four programs as `config/supervisord.conf`: agent-server, relay,
dashboard, scheduler. `lib/native_units.py` writes one `systemd --user` unit for
each, plus `karakos.target` to start them together:

```bash
python3 lib/native_units.py --out ~/.config/systemd/user --python "$PWD/.venv/bin/python"
systemctl --user daemon-reload
systemctl --user enable --now karakos.target
```

Units set `KARAKOS_HOME` and `WORKSPACE_ROOT` to the checkout and read
`config/.env`. A test keeps the program set and stop timeouts in step with
`config/supervisord.conf`.

## The browser sign-in service

Off by default. `bin/karakos browser install|start|stop|status` adds a fifth
systemd user unit, `karakos-browser-signin`, and runs the browser in a container,
so this one part needs Docker. See
[SECRETS.md](SECRETS.md#letting-an-agent-sign-in).

## Design notes

- **User units need linger.** They stop at logout unless
  `loginctl enable-linger $USER` is set. On WSL the distro can also shut down
  when the last session closes; test that, do not assume systemd keeps it up.
- **`Restart=always`, not `on-failure`.** A clean return from `main()` is exit 0
  and must still restart, as supervisord's `autorestart=true` does.
- **Backoff.** `RestartSteps=8` and `RestartMaxDelaySec=300` (systemd 254 or newer)
  stop a hard-down dependency at boot from becoming a tight restart loop, without
  parking the unit in `failed`.
- **Dashboard.** `next-server` is a child of the node process. `KillMode=mixed`
  and a port sweep before start stop a restart crash-looping on `EADDRINUSE`.
- **No PTY needed.** The agent server talks to the Claude CLI over stdin/stdout
  pipes (stream-json), not a terminal.
- **Network exposure.** The agent server listens on `127.0.0.1` only (`AGENT_SERVER_BIND`, default
  loopback). Leave it that way. The API starts agent sessions that can run shell commands and is
  guarded by one bearer token over plain HTTP, so if you must reach it from another machine, set
  `AGENT_SERVER_BIND` to a private-network address and firewall the port to that network, or front it
  with a TLS proxy. The dashboard listens on `DASHBOARD_BIND`. Setup writes `127.0.0.1`, or `0.0.0.0`
  when you open it to other devices. An older `config/.env` without that line still listens on all
  interfaces: add `DASHBOARD_BIND=127.0.0.1`, or firewall its port (`DASHBOARD_PORT`). To reach the dashboard from outside your home, see [REMOTE_ACCESS.md](REMOTE_ACCESS.md).
- **Logs** go to the journal, one `SyslogIdentifier` per program
  (`journalctl --user -u karakos-relay`).
- **Reload-on-commit.** Do not port auto-restart-on-commit as is. The agent server
  must never be bounced by a commit it is delivering a reply for, and the relay
  needs to drain in-flight handlers on SIGTERM first. Tracked as a follow-up.

## PATH and the install root

The units set `PATH` at generate time: the venv's `bin`, the directory holding `claude`, then the `PATH` of the shell that ran the generator. Generation fails if `claude` is not found. Re-run the generator after moving or upgrading the CLI.

`config/.env` is loaded as an `EnvironmentFile`, which overrides `Environment=` lines. To keep a stale `WORKSPACE_ROOT` in that file from winning, each `ExecStart` sets `WORKSPACE_ROOT` and `KARAKOS_HOME` through `env(1)`.

## Moving from a container install

Only `data/`, `logs/` and `inbox/` live in Docker named volumes; `config/`, `agents/` and `.karakos/` are bind mounts from the checkout, so the checkout you already have is the native one.

```bash
make down                        # the container must be stopped
bin/native-migrate.sh --dry-run  # shows what it would copy
bin/native-migrate.sh            # cp -a each volume into the checkout, drops WORKSPACE_ROOT from config/.env
bin/native-bootstrap.sh
```

The copy runs as root inside a throwaway container and the files are then `chown`ed to the user who ran the script, so the host uid does not have to match the image's. The script refuses to run while the container is up or when `data/`, `logs/` or `inbox/` already hold files; `--move-aside` renames such a directory to `<dir>.pre-native.<time>` first (a stale `data/build-queue.db` from an earlier host run is the usual case). It never deletes the volumes (`config_karakos-data`, `config_karakos-logs`, `config_karakos-inbox` for the default project): keep them, and the stopped container, for a day on native before removing them. To roll back, start the container again.

## Local install on a Mac

macOS 13 or newer (Apple silicon or Intel) can run Karakos directly under launchd, without a VM or Docker. It installs for the current account only, creates no account, uses no `sudo`, and writes plists only under `~/Library/LaunchAgents`.

### With the app

Open `Karakos.app`, choose **Local Install** and follow its windows. It needs no Homebrew, Terminal or administrator password. The app runs `bin/mac/karakos-local.sh`, which:

1. Asks macOS for Apple's command line tools when they are missing (choose Install in the window that macOS opens).
2. Downloads its own copies of uv, Python 3.12, Node, jq and the Claude CLI at pinned versions (checked against SHA-256 sums, except the Claude CLI, which comes from npm).
3. Lets macOS ask about the Desktop, Documents and Downloads folders, if you ticked them. In its question macOS calls the program `python3.12`. A refusal is fine.
4. Downloads Karakos, builds it, and opens the setup pages in your browser.

At least 8 GB of free space is needed. A finished step is skipped when you try again.

| Path | What it holds |
|---|---|
| `~/karakos` | Karakos with its settings, memory and conversations |
| `~/.karakos-local/` | Its own tools, the setup logs, a copy of the script, and the Claude folder of the agents (`CLAUDE_CONFIG_DIR`): your own `~/.claude` is neither read nor changed |
| `~/Library/LaunchAgents/` | `io.karakos.setup.plist` and one `org.karakos.*.plist` per service |
| `~/.config/karakos-setup/` | Saved drafts of the setup pages |

To uninstall, choose **Uninstall…** in the menu bar icon, or run `bash ~/.karakos-local/bin/karakos-local.sh uninstall`. This deletes `~/karakos`, `~/.karakos-local`, the setup drafts and the launch agents. Your other files, also those that Karakos changed, and your Discord messages stay. It only deletes a `~/karakos` that this installer made.

The same script has `status`, `start`, `stop`, `setup-url`, `url`, `password`, `logs` and `upgrade`. Upgrade a Local Install with `bash ~/.karakos-local/bin/karakos-local.sh upgrade`, not with `make upgrade-native`: the script keeps the separate Claude folder and its own tools.

Changing from Local Install to the [virtual machine](VM.md), or back, means installing again: uninstall one, then install the other. Nothing is carried over.

### From Terminal

The rest of this section installs from Terminal, with tools you provide yourself.

Prerequisites: Python 3.11 or 3.12, `git`, `node` and `npm`, and the Claude CLI (`claude`) on `PATH`. If any is missing, `install.sh --native` and `setup.sh --native` name the missing item and stop without installing anything.

### Install, status, stop, uninstall

```bash
bash install.sh --native          # clone, run setup wizard, install and start launchd jobs
bin/native-service.sh status      # print state and pid for each org.karakos.* job
bin/native-service.sh stop        # unload all jobs and wait for them to exit
bin/native-service.sh restart     # stop then start
bin/native-service.sh uninstall   # stop jobs and remove only this checkout's plists
```

Logs go to `logs/native/<program>.log`. `lib/native_launchd.py` writes one plist per program (`org.karakos.<program>.plist`, mode `0600`) that runs `lib/native_launch.py` to load `config/agent-ids.filtered` and `config/.env` at start, so no value from `config/.env` is placed in the plist. `uninstall` leaves `data/`, `config/` and the checkout in place and prints their paths.

### What to know

- **Account reach.** The agent runs as your macOS account and can reach whatever that account can reach (files, apps, credentials).
- **Sleep.** A Mac that sleeps stops answering until it wakes.
- **Sign-in required.** The services start when this account signs in at the screen, at the Mac or over screen sharing. A sign-in over SSH is not enough: the installer and `native-service.sh start` stop and say so. After a restart, nothing runs until this account signs in.

### Installing under another account

To isolate Karakos from your daily account, create a separate standard user with the system's own tools, sign in as that user, and run the installer from that session:

- **macOS:** Create the account in System Settings (Users & Groups) or with `sysadminctl`. Sign in to that account at the screen (fast user switching or a fresh login; SSH is not enough) and open `Karakos.app` there, which brings its own tools. From Terminal instead, install Python 3.11 or 3.12, git, node and the Claude CLI for that account, and run `bash install.sh --native` inside it. That account must stay signed in for the launchd services to run.
- **Windows:** Karakos runs in a virtual machine there. See [Installing under another Windows account](VM.md#installing-under-another-windows-account).
- **Linux:** From an account with `sudo`, install the prerequisites first, because the new account cannot: on Debian or Ubuntu, `sudo apt-get install git jq openssl python3-venv python3-yaml build-essential`, plus Node.js (with npm) and the Claude CLI where every account can reach them, such as `/usr/local/bin`. Create the account with `useradd -m` or `adduser`, enable lingering with `sudo loginctl enable-linger <user>`, open a real session with `sudo machinectl shell <user>@` (from the `systemd-container` package) or `ssh <user>@localhost`, confirm the user manager is up with `systemctl --user show-environment`, and then run `bash install.sh --native` there.
