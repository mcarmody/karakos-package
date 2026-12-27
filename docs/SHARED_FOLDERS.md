# Asking for a folder of the computer

On a Mac, the [virtual machine](VM.md#shared-folders) opens only the folders
that the owner chose. An agent can ask for one more.

**A request gives no access.** The list of shared folders belongs to the app
outside the virtual machine, and only that app can mount a folder. The part
inside the machine only asks, and shows what is shared.

The app in this release shares folders through **Shared folders…** in its menu,
but does not fetch or answer requests yet. Until it does, a request can be
refused in the dashboard, or ends after 24 hours.

## What an agent can ask

| Tool | What it does |
|---|---|
| `shared_folders` | The shared folders with name, mount, path and level, and the requests that wait |
| `request_folder` | Ask for a folder: `reason` (1 to 300 characters), `level` (`look`, the default, or `change`) and, if the agent knows it, `folder` (the name, 1 to 80 characters, never a path) |

`request_folder` returns at once. The agent gets a message when the request
ends and must not wait for it. If the folder is shared already with enough
access, the tool returns its path and asks nothing. A wrong name is not
reported: the machine does not know the folders of the computer.

The agent and the channel come from the running turn. Secrets are masked in the
reason and the name, and control characters and direction marks are removed.

On an installation that shares no folders (no `data/shared-folders.json`, or a
damaged one), both tools say so.

## Where the owner sees it

- **Discord:** one card in the channel of the turn, edited in place. It has no
  button. A turn without a Discord channel (the dashboard chat, a silent task)
  has no card.
- **Dashboard:** **Shared folders** under System, for accounts that may open
  Settings. It lists the folders, shows a waiting request with **Refuse** (there
  is no **Allow**: more access is given at the computer), and has **Stop
  sharing**. A stopped folder stays in the list, marked, until the app has taken
  it out of the virtual machine.

## How a request ends

| State | How | The agent is told |
|---|---|---|
| `allowed` | The app answered | The path and the level |
| `refused` | The app, or **Refuse** in the dashboard | That the owner refused, and not to ask for this folder again for 7 days |
| `failed` | The folder could not be added | That the virtual machine runs without it |
| `expired` | No answer in 24 hours | That nobody answered |
| `withdrawn` | Reserved; nothing sets it yet | Nothing |

A final state never changes. The message goes to the same channel, once, also
when the server restarts in between.

## The rules

- **24 hours.** A request ends 24 hours after it was made. This is checked
  whenever something reads it, once a minute, and at the start of the server.
- **7 days.** After a refusal, a request for the same folder name is refused at
  once for 7 days, from any agent. Case and spaces at the ends do not count, and
  a request without a name counts as a name of its own. The owner lifts it by
  bringing it up: in a turn that the owner's own message started, the agent may
  ask again. The server reads this from the turn, never from the agent. It knows
  the owner by `OWNER_DISCORD_ID`; without that setting the 7 days always apply.
- **Limits.** At most 3 requests wait at a time, and 1 for each agent. The same
  request again returns the one that waits.

## The script that the app calls

`bin/vm/guest-folders.sh` runs inside the machine, as the user `karakos`:

```bash
bash bin/vm/guest-folders.sh requests --json
bash bin/vm/guest-folders.sh settle 0123456789 allowed --name Recipes --mount Recipes --level look
bash bin/vm/guest-folders.sh settle 0123456789 refused
bash bin/vm/guest-folders.sh settle 0123456789 failed
bash bin/vm/guest-folders.sh stopped 0123456789
```

`requests --json` prints one line, at most 32 kB:

```json
{"requests":[{"id":"0123456789","agent":"Helper","folder":"Recipes","level":"look","reason":"To plan the dinners.","asked_at":"2026-01-05T10:00:00Z","expires_at":"2026-01-06T10:00:00Z"}],"stops":[{"id":"9876543210","mount":"Photos"}]}
```

`folder` is `null` when the agent does not know the name. `stopped` says that
the app took a **Stop sharing** over.

Exit `0` for done, `3` for an unknown or finished request, `1` otherwise. An
agent can run this script too. That changes only what a card says, never what is
mounted: the tools and the dashboard list only what `data/shared-folders.json`
holds, and the machine never writes that file.
