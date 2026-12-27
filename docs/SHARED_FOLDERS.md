# Asking for a folder of the computer

On a Mac, the [virtual machine](VM.md#shared-folders) opens only the folders
that the owner chose. An agent can ask for one more.

**A request gives no access.** The list of shared folders belongs to the app
outside the virtual machine, and only that app can mount a folder. The part
inside the machine only asks, and shows what is shared.

The Karakos app on the Mac fetches the requests about every 30 seconds while the
virtual machine runs. The person answers in the app, or on
[another device](APPROVE_ELSEWHERE.md) once that is set up. The app does not come
to the front and shows no notification of its own.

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

- **App:** the menu bar icon gets a "?", the menu starts with **Answer…**, and
  **Shared folders…** shows a row for each waiting request. The window shows
  what the agent says. The owner always chooses the folder in the macOS file
  panel, also when the agent named one, and picks **Look only** or **Look and
  change**. **Allow and restart** adds the folder and restarts the virtual
  machine after the current work. A folder that is shared already with enough
  access needs no restart. **Refuse** takes one press.
- **Discord:** one card in the channel of the turn, edited in place. It has no
  button that a press sends to the bot: a press in Discord never approves. When
  answering from another device is set up and a device is added, a waiting card
  has one link, **Answer with passkey**, to your address; cards that already wait
  get it too. A finished card has no link. A turn without a Discord channel (the
  dashboard chat, a silent task) has no card.
- **Dashboard:** **Shared folders** under System, for accounts that may open
  Settings. It lists the folders, shows a waiting request with **Refuse** (there
  is no **Allow**: more access is given at the computer), and has **Stop
  sharing**. A stopped folder stays in the list, marked, until the app has taken
  it out of the virtual machine.
- **Another device:** a phone or another computer with a passkey, on a page that
  the app serves. The owner chooses the folder and the level there, as at the
  Mac. See [Answering from another device](APPROVE_ELSEWHERE.md).

## How a request ends

| State | How | The agent is told |
|---|---|---|
| `allowed` | The app, or an added device through the app | The path and the level |
| `refused` | The app or an added device, or **Refuse** in the dashboard | That the owner refused, and not to ask for this folder again for 7 days |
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

## How an answer reaches the machine

The app calls `karakos-vm.sh folders settle`. The script writes the answer to
`~/Library/Application Support/Karakos/folder-answers.tsv` first, then calls
`guest-folders.sh` in the machine, and removes the line when the machine
confirms it (exit `0` or `3`). An answer that did not arrive is sent again at
the next fetch, for 48 hours. Until then the app hides that request.

- For `allowed`, the name, mount and level are read from the Mac's own list when
  the answer is sent, never from the request. If the folder is not in the list
  any more, the answer is `failed`.
- An `allowed` answer is written down before the restart, so that it is not lost
  when the app ends. It is sent only when the machine runs with the folder.
- A long name of a folder on the Mac, or one with `\`, is made to fit; the
  request still ends.

**Stop sharing** in the dashboard is carried out by `karakos-vm.sh folders
stops`: the folder leaves the Mac's list, the machine is told, and one restart
follows without a wait. The app asks nothing, because the owner confirmed it in
the dashboard and it gives less access. Something in the machine could ask for
this without the owner; the result is less access and one restart.

What the app reads from the machine is shown as plain text only. It is limited
in size and length, and control characters and direction marks are removed.

## The script that the app calls

`bin/vm/guest-folders.sh` runs inside the machine, as the user `karakos`:

```bash
bash bin/vm/guest-folders.sh requests --json
bash bin/vm/guest-folders.sh settle 0123456789 allowed --name Recipes --mount Recipes --level look
bash bin/vm/guest-folders.sh settle 0123456789 refused
bash bin/vm/guest-folders.sh settle 0123456789 failed
bash bin/vm/guest-folders.sh stopped 0123456789
bash bin/vm/guest-folders.sh address https://approve.example
bash bin/vm/guest-folders.sh address none
```

`requests --json` prints one line, at most 32 kB:

```json
{"requests":[{"id":"0123456789","agent":"Helper","folder":"Recipes","level":"look","reason":"To plan the dinners.","asked_at":"2026-01-05T10:00:00Z","expires_at":"2026-01-06T10:00:00Z"}],"stops":[{"id":"9876543210","mount":"Photos"}]}
```

`folder` is `null` when the agent does not know the name. `stopped` says that
the app took a **Stop sharing** over.

`address` says where the owner can answer from another device, for the link on
the card; `none` takes the link away. The app calls
`karakos-vm.sh folders approve-address` after a change and after each start of
the machine. Only `https://` with a host name (and a port) is accepted. An agent
can set another address too. That gives nothing: a passkey works only for its own
host, and the page that the app serves shows the request itself.

Exit `0` for done, `3` for an unknown or finished request, `1` otherwise. An
agent can run this script too. That changes only what a card says, never what is
mounted: the tools and the dashboard list only what `data/shared-folders.json`
holds, and the machine never writes that file.
