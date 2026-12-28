# The Karakos virtual machine (macOS and Windows)

On macOS and Windows, Karakos installs inside a private Ubuntu 24.04 machine
and runs natively inside it (`systemd --user` units, no Docker required).
`Karakos.app` offers this and a [Local Install](NATIVE.md#local-install-on-a-mac)
directly on the Mac.

- **macOS:** a Lima VM using Apple's Virtualization framework (`vmType: "vz"`),
  managed by `bin/vm/karakos-vm.sh` (or the `Karakos.app` wrapper in
  `desktop/macos/`).
- **Windows:** a WSL2 distribution, managed by `bin/vm/karakos-vm.ps1` (or
  the `KarakosSetup.exe` wrapper in `desktop/windows/`).

Both platforms use the same names:

| Item | Value |
|---|---|
| Machine / distro name | `karakos` |
| Guest user | `karakos` |
| Checkout inside guest | `~karakos/karakos` |
| Guest bootstrap script | `bin/vm/guest-bootstrap.sh` |
| Control scripts | `bin/vm/karakos-vm.sh` (macOS), `bin/vm/karakos-vm.ps1` (Windows) |

On Windows, the installer also writes an empty marker file `/etc/karakos-vm`
inside the distribution. If a WSL distribution named `karakos` already exists
without that marker, `create` and `uninstall` refuse to touch it and exit `4`.

## Where its files live

### macOS

| Path | What it holds |
|---|---|
| `~/Library/Application Support/Karakos/lima/` | Pinned Lima 2.3.1 binary downloaded and SHA-256 verified by `karakos-vm.sh` |
| `~/Library/Application Support/Karakos/bin/karakos-vm.sh` | Installed copy of the control script |
| `~/Library/Application Support/Karakos/vm-template/karakos.yaml` | Copy of `vm/lima/karakos.yaml` |
| `~/Library/Application Support/Karakos/vm/` | Default `LIMA_HOME` (VM disk and state) |
| `~/.karakos-vm/` | Fallback `LIMA_HOME` when the longer path would exceed macOS's 103-byte Unix socket path limit (40 bytes reserved) |
| `~/Library/LaunchAgents/io.karakos.vm.plist` | LaunchAgent that runs `karakos-vm.sh start` at login |
| `~/Library/Application Support/Karakos/shared-folders.tsv` | The [shared folders](#shared-folders), readable by your account only |

Override defaults with `KARAKOS_APP_SUPPORT`, `KARAKOS_LIMA_HOME`,
`KARAKOS_LIMA_TEMPLATE`, or `KARAKOS_LAUNCH_AGENTS_DIR`.

### Windows

| Path | What it holds |
|---|---|
| `%LOCALAPPDATA%\Karakos\vm\` | WSL2 distribution disk (`ext4.vhdx`) |
| `%LOCALAPPDATA%\Karakos\cache\` | Temporary Ubuntu 24.04 rootfs download (deleted after import) |
| `%LOCALAPPDATA%\Karakos\bin\karakos-vm.ps1` | Installed copy of the control script |
| `%LOCALAPPDATA%\Karakos\bin\resume.ps1` | Temporary resume script used when WSL requires a reboot |
| `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Karakos.lnk` | Start menu shortcut that runs `karakos-vm.ps1 open` |
| Task Scheduler: `Karakos VM` | At-logon task that keeps the WSL distribution running |
| `HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce\KarakosSetupResume` | One-time resume entry after a WSL-install restart |
| `%USERPROFILE%\.wslconfig` | Global WSL2 settings (only edited if you approve it) |

## Shared folders

On a Mac, the virtual machine opens only the folders of the computer that you
choose. It starts with none. Choose them in the app during the installation, or
later under **Shared folders…** in the menu bar. Windows has no shared folders
yet, and a [Local Install](NATIVE.md#local-install-on-a-mac) has no list,
because Karakos runs there as you.

### What can and cannot be shared

Any folder that your account can read, on this disk, on another disk under
`/Volumes`, in iCloud Drive or in another cloud folder. At most 20, and no
folder that is the same as, inside, or around one that is shared already.

These are refused, also when they are reached through a link:

- the whole disk, your home folder, and any folder that holds your home folder;
- a folder that is, holds, or lies inside `/System`, `/Library`,
  `/Applications`, `/usr`, `/bin`, `/sbin`, `/private`, `/opt`, `/dev`,
  `/cores`, `~/Library`, Karakos's own folders (also `~/karakos` and
  `~/.karakos-local`), or the Karakos app itself;
- `/Volumes` itself;
- a hidden folder of your home folder (a name that starts with a dot), and
  everything inside one;
- a name with a control character or with `{{`.

Two parts of `~/Library` are allowed: a folder inside iCloud Drive
(`~/Library/Mobile Documents/com~apple~CloudDocs`), and a folder two or more
levels inside `~/Library/CloudStorage`.

The list is kept on the Mac. Nothing that the virtual machine says can add a
folder or raise a level. An agent can [ask for a folder](SHARED_FOLDERS.md); the
request gives no access. You answer it at the Mac, or from
[another device](APPROVE_ELSEWHERE.md) that you added with a passkey.

### The two levels

| Level | What an agent may do |
|---|---|
| **Look only** (`look`, the default) | Open and read. The folder is mounted read-only |
| **Look and change** (`change`) | Also add, edit and **delete** |

After each start, Karakos checks that every folder can be listed, and that a
**Look only** folder refuses a new file. If such a folder accepts one, the
virtual machine stops and the folder is no longer shared.

### The restart

A change to the folders restarts the virtual machine. To add a folder or raise a
level, Karakos first waits until the agents have finished their current work
(**Restart now** skips the wait). Removing a folder or lowering a level does not
wait.

If the machine does not start with a new folder, or cannot list it, it starts as
it was before, without that folder. A removal or a lower level is never undone:
the machine stays stopped instead.

A folder that is moved, deleted or replaced by a link is left out at the next
start. It stays in the list as **Not found** and is mounted again when it is
back.

Stopping to share a folder does not take back what an agent already copied or
remembers.

### Where they appear

Each folder is at `~karakos/shared/<name>` in the virtual machine, where
`<name>` is the folder's own name with other characters than letters, digits,
`.`, `_` and `-` replaced by `-`, and `-2`, `-3` for a name that is in use.
The agents find the names, without the paths on your Mac, in
`data/shared-folders.json` of the checkout inside the machine.

### Commands

```bash
vm="$HOME/Library/Application Support/Karakos/bin/karakos-vm.sh"
bash "$vm" folders list
bash "$vm" folders check "$HOME/Documents/Recipes"
bash "$vm" folders add "$HOME/Documents/Recipes" --level look
bash "$vm" folders apply --when-idle
```

| Verb | What it does |
|---|---|
| `folders list [--json]` | The list, each with `ok`, `missing` or `pending` (not mounted like this yet) |
| `folders check PATH` | Exit `0` if the folder may be shared, else exit `3` with the reason. `--with OTHER` also counts a folder that is chosen and not listed yet |
| `folders add PATH [--level look\|change]` | Adds to the list |
| `folders set ID --level look\|change` | Changes a level |
| `folders remove ID` | Removes from the list |
| `folders apply [--when-idle] [--progress-json]` | Makes the machine match the list, with a restart if something differs |
| `folders requests --json` | The [folder requests](SHARED_FOLDERS.md) of the machine, after it sends the answers that are kept. Two lines: the machine's JSON, unchanged, and the ids of the answers that are still kept. The JSON is empty, with a warning, when the machine gives no usable answer in 15 seconds |
| `folders approve-address ADDRESS\|none` | Tells the machine the address of [answering from another device](APPROVE_ELSEWHERE.md), for the link on the card. Only `https://` with a host name is accepted |
| `folders settle REQUEST_ID allowed FOLDER_ID [--later]` | Answers a request with a folder of the list. `--later` only writes the answer down; `folders requests` sends it when the machine runs with the folder |
| `folders settle REQUEST_ID refused` or `failed` | Answers a request |
| `folders stops [--progress-json]` | Carries out **Stop sharing** from the dashboard: removes those folders and restarts once, without a wait |

`add`, `set` and `remove` change the list only; run `folders apply` after them.
The app uses `requests`, `settle` and `stops` to answer an agent.
`create` also takes `--folder look:PATH` and `--folder change:PATH`, any number
of times. It checks all of them before it downloads anything.

## Sizes and how to change them

Defaults are identical on both platforms:

- **CPUs:** `2`
- **Disk:** `30` GiB
- **Memory:** `4` GiB, or half of the computer's RAM when that is less, and
  never under `3` GiB

Pass sizing options to `create`:

```bash
# macOS
bash bin/vm/karakos-vm.sh create --memory 6 --disk 40 --cpus 4 --lan
```

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Karakos\bin\karakos-vm.ps1" create -Memory 6 -Disk 40 -Cpus 4 -Lan
```

`create` options:

| macOS flag | Windows flag | Meaning |
|---|---|---|
| `--memory GiB` | `-Memory GiB` / `--memory GiB` | Memory limit in GiB |
| `--disk GiB` | `-Disk GiB` / `--disk GiB` | Disk size in GiB |
| `--cpus N` | `-Cpus N` / `--cpus N` | Virtual CPU count |
| `--lan` | `-Lan` / `--lan` | Allow other devices on your network to reach the dashboard |
| `--folder look:PATH`, `--folder change:PATH` | not yet | [Share a folder](#shared-folders); may be repeated |
| `--branch REF` | `-Branch REF` / `--branch REF` | Git branch or tag to install (default `main`) |
| `--cli` | `-Cli` / `--cli` | Run the terminal setup wizard (`bin/setup-cli.py`) after create |
| `--gui` | `-Gui` / `--gui` | Open the browser setup wizard after create |
| `--answers FILE` | `-Answers FILE` / `--answers FILE` | Install from an answers JSON file without questions. With `--cli` or `--gui`, setup only starts from those answers |
| `--progress-json` | `-ProgressJson` / `--progress-json` | Emit one JSON line per step (`step`, `status`, `text`, `percent`) |

On macOS, `create` applies memory, disk, and CPU size only when creating a new
VM; re-running `create` on an existing VM starts it and keeps its size.

### Windows note: `.wslconfig` is shared by all WSL distributions

In WSL2, memory, processor count, and `networkingMode=mirrored` apply to
**every** WSL distribution on the PC together through `%USERPROFILE%\.wslconfig`.
When you pass no `-Memory`, `-Cpus`, or `-Lan` flag, `karakos-vm.ps1` does not
touch `.wslconfig`.

If you do pass one of those options and `.wslconfig` needs changes:

1. The script shows the exact lines it would set under `[wsl2]`.
2. It asks for confirmation (in the app, the `wslconfig` screen does this).
3. If approved, it saves a timestamped backup next to the original file
   (`.wslconfig.bak.YYYYMMDD-HHmmss`) and writes the merged file.
4. Changes take effect the next time WSL restarts.

## Control script verbs

Both `bin/vm/karakos-vm.sh` and `bin/vm/karakos-vm.ps1` support the same eleven
verbs. `karakos-vm.sh` also has `folders` (see [Shared folders](#shared-folders)):

| Verb | Options | What it does |
|---|---|---|
| `create` | sizing/mode flags above | Installs Lima/WSL if needed, creates the `karakos` machine, runs `bin/vm/guest-bootstrap.sh`, sets up login start, optionally opens setup |
| `start` | `--progress-json` | Starts the VM/distro and `karakos.target` (Windows also ensures the keep-alive task runs) |
| `stop` | `--progress-json` | Stops `karakos.target` (on Windows) and stops the VM/distro |
| `status` | `--json` | Prints state (`absent`, `stopped`, `starting`, `running`), `setup_done`, `dashboard_url`, `version`, defaults, and host specs. Windows JSON also includes `wslconfig_note` and `wsl_installed` |
| `open` | none | Opens the dashboard URL (or setup URL if setup is not done) in your default browser; Windows starts the distro first if stopped |
| `url` | none | Prints the dashboard URL once available |
| `password` | none | Prints `DASHBOARD_PASSWORD` from `~/karakos/config/.env` (terminal only; refuses when stdout is redirected) |
| `setup-url` | none | Asks the guest setup server for a fresh single-use setup URL via `bin/vm/guest-setup-url.sh` |
| `logs` | none | Follows `journalctl --user -u 'karakos-*' -f` in a terminal, or prints the last 100 lines when output is redirected |
| `upgrade` | `--branch REF` / `-Branch REF` (Windows also accepts a positional ref), `--progress-json` | Runs `bin/native-upgrade.sh` inside the guest with `KARAKOS_REF` |
| `uninstall` | `--yes` / `-Yes`, `--progress-json` | Removes the login item, deletes the `karakos` VM/distro, and removes Karakos's own app folder. Asks you to type `karakos` unless `--yes` is given |

The `status --json` payload has this shape:

```json
{
  "state": "running",
  "setup_done": true,
  "dashboard_url": "http://127.0.0.1:3000",
  "version": "2.5.0",
  "defaults": { "memory": 4, "disk": 30, "cpus": 2 },
  "host": { "memory": 16, "disk_free": 212, "cpus": 8 }
}
```

## Ports and network access

| Port | Purpose | Exposure |
|---|---|---|
| `3000` (or `DASHBOARD_PORT`) | Web dashboard | Loopback (`127.0.0.1`) by default; open to the LAN with `--lan` / `-Lan` |
| `8790` | Setup server (`bin/setup-server.py`) | Always loopback (`127.0.0.1`) only. Never exposed by `--lan` / `-Lan` |
| `18791` (or `AGENT_SERVER_PORT`) | Agent server HTTP API | Inside the guest on loopback only |

How `--lan` / `-Lan` works:

- **macOS:** updates the VM template's port forward for guest port `3000` from
  `hostIP: 127.0.0.1` to `hostIP: 0.0.0.0`. No administrator password is
  needed, and port `8790` stays bound to `127.0.0.1`.
- **Windows:** proposes adding `networkingMode=mirrored` under `[wsl2]` in
  `%USERPROFILE%\.wslconfig`. Because that file is global, it applies to every
  WSL distribution on the PC.

Opening the dashboard to other devices takes two settings. `--lan` / `-Lan`
opens the computer's side. On Windows the dashboard inside the machine must also
listen on the network: **Open the dashboard from other devices** in setup
(`dashboard_lan`) writes `DASHBOARD_BIND`. With `-Lan`, setup starts with it
switched on; an answers file must set it itself. On macOS `--lan` is enough, and
the setup choice alone does nothing.

The dashboard serves plain HTTP and is protected by its password.

## Start at login

- **macOS:** `create` writes `~/Library/LaunchAgents/io.karakos.vm.plist`
  (`io.karakos.vm`, `RunAtLoad: true`) to run `karakos-vm.sh start` at login.
- **Windows:** WSL stops a distribution when no Windows process holds it open.
  `create` and `start` register a Task Scheduler task named `Karakos VM` that
  runs `conhost.exe --headless wsl.exe -d karakos -u karakos --cd / --exec sleep infinity`
  at logon with no execution time limit.

## Installing under another Windows account

To keep Karakos away from your daily account, install it in a separate one. The
installer creates no account.

1. In your own account, open **Settings > Accounts > Other users** and add an
   account. A standard user is enough.
2. Sign in to the new account and open `KarakosSetup.exe` there. If the PC does
   not have WSL yet, Windows asks for an administrator's password. If it needs a
   restart, sign in to the same account afterwards: the setup that goes on after
   the restart belongs to that account.
3. Go back to your own account with **Switch user**, not **Sign out**.

What to know:

- **It must stay signed in.** The `Karakos VM` task starts when that account
  signs in and runs only while it is signed in. After a restart, sign in to it
  once.
- **The machine is its own.** WSL keeps a separate list of distributions for each
  Windows account, so your own account does not see `karakos`, and `.wslconfig`
  is the new account's too.
- **One account per PC.** The task name `Karakos VM` and the ports `3000` and
  `8790` are shared by the whole PC. If Karakos is already in another account,
  uninstall it there first. That deletes its memory and conversations.

For a Mac or a Linux computer, see
[Installing under another account](NATIVE.md#installing-under-another-account).

## Upgrade

```bash
# macOS
bash ~/Library/Application\ Support/Karakos/bin/karakos-vm.sh upgrade
bash ~/Library/Application\ Support/Karakos/bin/karakos-vm.sh upgrade --branch v2.6.0
```

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Karakos\bin\karakos-vm.ps1" upgrade
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Karakos\bin\karakos-vm.ps1" upgrade -Branch v2.6.0
```

Both run `bin/native-upgrade.sh` inside the guest.

## Uninstall

```bash
# macOS
bash ~/Library/Application\ Support/Karakos/bin/karakos-vm.sh uninstall
```

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Karakos\bin\karakos-vm.ps1" uninstall
```

Type `karakos` when prompted (or pass `--yes` / `-Yes` for unattended runs).
This deletes the `karakos` VM or WSL distribution, its settings, its memory,
and its conversations. On Windows, WSL itself is left installed. Your Discord
bot still exists in the Discord developer portal if you want to delete it
there.

On macOS, Lima keeps the Ubuntu image that it downloaded in
`~/Library/Caches/lima` (about 2.5 GB). Uninstall leaves it, because other Lima
machines share that folder. If you use Lima for nothing else, delete the folder.

## Seeing the dashboard password again

Run the `password` verb in an interactive terminal (it refuses to print when
stdout is redirected):

```bash
# macOS
bash ~/Library/Application\ Support/Karakos/bin/karakos-vm.sh password
```

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Karakos\bin\karakos-vm.ps1" password
```

## Exit codes

| Code | Meaning | What to do |
|---|---|---|
| `0` | Done | Nothing else needed |
| `1` | General failure | Read the error line (or run `logs`). On setup failure, re-running `create` resumes from completed steps |
| `2` | Usage error | Check the verb and option names (`--help` on macOS, or the verb list above) |
| `3` | Restart required (Windows), or a folder that cannot be shared (macOS) | Windows: save your work and restart the PC; setup resumes after sign-in. macOS: the message says why |
| `4` | Not supported, or name taken | macOS requires macOS 13+; Windows requires build 19041+ with virtualization enabled in firmware. On Windows, exit `4` also means a non-Karakos WSL distro named `karakos` already exists |
| `7` | A folder could not be added (macOS) | Karakos runs without it. Add it again under **Shared folders…** |
| `5` | Download or checksum failure | Check your internet connection and retry `create`. Finished downloads and steps are kept |
