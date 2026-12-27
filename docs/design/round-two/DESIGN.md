# Karakos installer and dashboard, round two

Design only. Nothing in `karakos-package` was changed, committed or opened as a pull request.
The people, places and data in every frame are invented.

## What this version changes

- The first window and the first setup page say what Karakos is, what it does, what it needs and what leaves the computer.
- Two new setup pages, **About you** and **Your assistant**. The first message proves that it read them.
- A **More agents** page, with a new agent made from a name and a job.
- The memory settings page is gone. There is no recall limit by default. The dashboard explains the real memory.
- Folders are chosen in the installer. The agent can ask for more. The owner answers there or from another device.
- One checklist card in Discord, edited in place.
- The Memory page opens on the map.
- Chat is the #general channel, with the same rows as Discord.
- Everything after the installation works from another device, once an HTTPS address exists.

**Three parts are large. Start them first or cut them on purpose:**

1. **Local Install on a Mac does not exist in the package.** `bin/native-install.sh` uses Linux systemd. The Mac needs its own launchd version.
2. **Approval from another device needs an HTTPS address that ends outside the virtual machine.** Passkeys do not work on a plain home address such as `http://hearth.local`.
3. **Windows folder sharing needs a test before it is built.** See "Test on real machines first".

## Files

- Drawings: this folder. `python3 render.py` draws every frame into `renders/` (not committed). A selection is in `shots/`.
- App windows and menus: `native.html`. Setup and approval pages: `wizard.html?p=`. Dashboard: `dash.html?p=&s=`. Discord: `discord.html?p=`.
- Exact copy for every frame is in `native.js`, `wizard.js`, `dash.js` and `discord.js`. Use those words.
- The drawings use some inline `style` attributes. The setup server's content rules forbid them, so move them to classes.

## 1. App windows

**Mac order:** welcome → where → folders → progress → browser → done. "Change…" on the *where* window opens the size sheet.

**Windows order:** welcome → size → folders → then the existing WSL, administrator, restart and progress windows. Windows offers only the Virtual Machine this round, so there is no choice to show.

| Window | Rule |
|---|---|
| welcome | New. What it does, where you talk, what it needs |
| where (Mac) | Exactly "Virtual Machine" and "Local Install". Virtual Machine is selected and marked Recommended |
| size | Now a sheet with standard values. Most people never open it |
| folders | Empty is a valid answer. "Look only" is the default for a new row. "Look and change" includes deleting, and the window says so |
| folders-local (Mac) | No list, because it would promise a limit that does not exist. It triggers the macOS questions for Desktop, Documents and Downloads while the person is there |
| done | Offers "Answer from your phone", for the Virtual Machine only |

- "Install it somewhere else…" opens one help page for a second Mac account, a second Windows account, a Linux user and another computer. The installer creates no accounts. **The setup server does not exist yet at that point**, so ship the page inside the app or in the online docs.
- To move from one kind to the other, the person installs again. Say so in the docs.
- Local Install needs its own uninstall text. The drawn text speaks of a virtual machine.
- These states keep their current design: cancel, failed, unsupported, taken, starting, resumed, removing, gone.
- Menus gain "Shared folders…" and "Answer from another device…". A waiting request puts "Answer…" first and a "?" on the icon. Local Install shows neither item.

## 2. Setup pages in the browser

Four needed steps: **About you, Your assistant, Claude, Discord**. Then **More agents, Connect more, Review and install**, which can all be passed.

The names come first because the Discord guide uses the assistant's name.

| Field | Page | Needed | Goes to |
|---|---|---|---|
| Your name | About you | yes | `OWNER_NAME` |
| Where you live | About you | no | `HOME_LOCATION` |
| Time zone | About you | taken from the computer | `TZ` |
| Who else is at home | About you | no | persona file |
| What should it help with (chips) | About you | no | persona file |
| Anything else | About you | no | persona file |
| Name | Your assistant | yes | `SYSTEM_NAME` and the main agent's name. Today these are two questions |
| How should it talk: Plain, Warm, Dry, Formal | Your assistant | default Warm | persona file |
| In your own words | Your assistant | no | persona file |
| Ask me first / Go ahead, then tell me | Your assistant | default Ask me first | persona rules file |
| Extra agents: name, job, voice, channel | More agents | no | `bin/create-agent.sh`, role `custom` |

**Moved or removed**
- Memory page: removed, with all four fields.
- Network page: removed. Show a port question only if the port is taken. The app window already asks about other devices at home.
- Spending limits: a row in Connect more, with the current defaults.
- Model choice: behind "Choose the models" on the Claude page. No page for other providers.

**Rules**
- **The first-boot interview must change.** Today any file in `agents/<name>/persona/` stops it. The template `agents/templates/onboarding.md` must greet first, confirm what setup gave, and ask only for what is missing.
- That greeting goes to Discord, and the *done* page quotes it. Chat is then never empty.
- "Ask me first" is guidance to the agent, not a lock. The permissions of mail, calendar and the rest are the real limit.
- A custom agent needs **its own channel**. An agent without its own bot does not hear an @mention. Setup can already create channels.
- Agent names must fit `^[a-z][a-z0-9-]*$`. Accept "Ledger" and store `ledger`.
- The start page line "It sees only the folders, mail and calendars that you connect" is true for the Virtual Machine only. For Local Install use: "It runs as you on this Mac, so it can open your files. Mail and calendars work only when you connect them."

## 3. Shared folders

### How a request runs

1. The agent calls a request tool with a reason, a level and a folder name if it knows one.
2. The Karakos app **fetches** the request from the virtual machine. The machine never calls the host.
3. A card appears in Discord and in Chat. The menu bar icon gets its "?".
4. The owner answers in the app, or on the approval page with a passkey.
5. **Mac:** the app waits for the current work to end, restarts the machine and wakes the agent with the new path. **Windows:** no restart is planned.
6. The Discord card changes to its final state.

| State | What the owner sees |
|---|---|
| Asks, folder named | Reason, folder, size, level, Refuse and Allow |
| Asks, folder unknown | The same, with a folder picker. The agent cannot see host folder names |
| Restarting | Messages wait. Nothing is lost |
| Allowed, refused, already answered | One plain result each |
| No answer in 24 hours | The request ends |
| Did not work | The machine starts without the folder, and the page says so |

After a refusal, the agent does not ask for the same folder for 7 days unless the owner brings it up. The 24 hours and the 7 days are my proposals.

### Security rules

These are requirements, not style.

1. **The app outside the virtual machine owns the list.** The machine can only ask.
2. **The approval page comes from the app, on its own address.** HTTPS ends at the app. If the machine served the page, it could show one folder and get a signature for another.
3. **Do not reuse the dashboard's passkeys.** They live inside the machine.
4. **A press on a Discord button never approves.** The machine handles those presses. The card only links to the page.
5. **An unknown device sees nothing.** No folder name, no size, no Refuse button. Only a device added in the app sees the request.
6. **Browsing folders needs a passkey check first.** The picker shows real folder names.
7. **More access needs the passkey. Less access needs one press.** Stop sharing, refuse and lower the level never ask for it. The dashboard may therefore offer "Stop sharing".
8. **The signed challenge names the request, the folder and the level.** It works once.
9. **Devices are added only by a code that the app shows.** It works once, for 10 minutes.
10. **Never share these:** the disk root, the home folder, Library or Windows system folders, and Karakos's own folder. Resolve links before the check.
11. **Mount only the chosen folders.** Do not mount the disk and limit it inside. A reported escape from another agent product used exactly that kind of wide share (source below).
12. Check "Look only" at the mount, not in the agent's instructions.
13. A wrong guess by the agent tells it nothing. It does not learn if a folder exists.

**If there is no HTTPS address:** the owner answers in the app, also over screen sharing. The Discord card says so. The current remote access guide covers nginx on Ubuntu only, so Mac and Windows need a new guide.

## 4. Dashboard

### Chat

- The page shows #general. The history route now filters on `channel='dashboard'`, so Discord never appears. Remove that filter and read the shared history.
- Rows match Discord: picture, name, time, replies, reactions, files, day lines. The colours stay Karakos's.
- The channel name opens a menu with the other channels. Reload, clear and pause move into "…".
- A message typed here also goes to Discord under the owner's name, through a webhook. The bot invite then needs the Manage Webhooks permission. The relay must treat that message as the owner's and must not answer it twice.
- If Discord is out of reach, chat goes on. Those messages carry "Only here so far" and are sent later.
- The relay stores file names, not files. Images in Chat need the file or a fresh link.

### Memory

- Three tabs: **Map** (default), **List**, **How it works**.
- Port the map engine in `vendor/mapEngine.js`.
- The search box also takes a whole message and shows **what the agent would recall for it**.
- A new install shows the facts from setup and one line that explains the dots.

Needed on the server:

| Need | Why |
|---|---|
| `GET /graph/map`: entities with positions and fact counts, plus links | There is no bulk endpoint now |
| A recall preview endpoint | Feeds "try a message" |
| Free-text entity kinds sorted into People, Work, Things and Places | The map has four colours |

**Recall and fading must change to match the page:**
- `system/hooks/inject-recall.py` stops at 6 facts and 2,400 characters. Replace both with a relevance cut-off. Keep only a high safety ceiling.
- Conversation notes now fade, are archived, and are deleted 30 days later. By the current sums even the most important note is archived after about 64 days. Let age change the order only, and delete nothing by default.
- **If this change does not ship, change the "Over time" text on How it works.** It would be untrue.
- `system/` is a protected path, so the recall change is reviewed by a maintainer.

### Shared folders page

It is new, under System. States: list, request waiting, empty, Local Install, stop sharing. For Local Install it shows what macOS allows and where to change it.

## 5. Discord cards

**One message for each turn, edited in place.** It replaces the present tool lines, up to 12 in a turn.

| State | Title | Accent |
|---|---|---|
| Working, with a list | the job | yellow |
| Working, no list | "Working", plus the last step only | yellow |
| Waiting for you | the job, plus the question | blue |
| Done | "Done: …" | green |
| Finished with an item open | "Finished with one item open". Never "Done" | yellow |
| Stopped | "Stopped: …" and who stopped it | pink |

- Use a Components V2 container. The limits are 40 components and 4,000 characters in a message, and such a message cannot also have normal text.
- Give the agent a `checklist` tool. The headless Claude sessions that we run have no built-in task list.
- Create the card at the first tool call. Edit it at most every 5 seconds, and at once for a final state.
- More than 10 items: show two done, the current one and three to come, with counts for the rest.
- A question is **also** sent as a normal message. An edit does not notify anyone.
- Stop calls the existing interrupt. Accept it from the owner only.
- Mask secrets in step text with `lib/redact.py`. Allow no mentions.
- After a restart, find the open card and edit it. Do not post a second one.
- The answer is its own message after the card.

## Suggested build order

1. Setup pages, persona files and the new first message. Remove the Memory and Network pages.
2. The checklist card and the Chat mirror.
3. Folder choice in the installer, the request tool, and answers in the app.
4. Memory map, recall and fading.
5. Approval from another device.
6. Local Install on a Mac.

Steps 1 and 2 answer most of the feedback from the first trial and need no work outside the virtual machine.

## Test on real machines first

- **Windows:** can WSL mount one single folder, and mount it read-only? An old Microsoft post says that the root of such a mount must be a whole drive. If that still holds, all of C: sits inside the machine behind its root user, which breaks rule 11. In that case do not ship Windows folder sharing in this form.
- **Mac:** which program does macOS name when a background agent opens Documents? The question must say Karakos, and it needs a signed-in session.
- **Mac:** macOS also guards some other places, such as network and removable disks. Check the "everything else is open" sentence before release.
- **Mac:** does `limactl edit` change the folder list on our template without data loss?
- **Discord:** can the webhook use the owner's name and picture in our setup? I did not confirm it.

## Settled

- Approval from another device is part of this version. It is built after the parts that do not need an HTTPS address.
- Old conversation notes are kept. Age changes only the order in which they come back.

## Checks

- **Done:** 83 frames rendered in Chromium: desktop, 390 px phone, light, and a dark or night sample of each surface except Discord, which was drawn dark only. No page errors, no sideways scroll, no clipped text found by the script. All phone buttons and links reach 44 px. I looked at a sample of every page type and state, not at each of the 83 files at full size.
- **Contrast:** 23 small misses remain against my own targets. They are system link blue, one menu badge, the small "APP" tag, and 11 to 13 px captions and timestamps. Discord's own colours were left out.
- **Not done:** no real Mac, Windows PC, iPhone, Safari, Discord client or screen reader. No code was tested. The Discord frames are a stand-in for its look. The Discord step and the Memory list keep their current design and were not redrawn.

## Sources

- [Passkeys are bound to a domain (web.dev)](https://web.dev/articles/webauthn-rp-id)
- [Lima: edit an instance](https://lima-vm.io/docs/reference/limactl_edit/) and [Lima: mounts](https://lima-vm.io/docs/config/mount/)
- [The Claude Cowork sandbox escape through a wide share (The Next Web)](https://thenextweb.com/news/claude-cowork-sandbox-escape-mac-files-sharedroot)
- [Discord Components V2 (discord.js guide)](https://discordjs.guide/popular-topics/components-v2) and [Discord message components](https://docs.discord.com/developers/docs/interactions/message-components)
- [Apple developer forum: folder permission for background programs](https://developer.apple.com/forums/thread/793660) and [Permissions, privacy and TCC (Eclectic Light)](https://eclecticlight.co/2025/11/08/explainer-permissions-privacy-and-tcc/)
- [Microsoft: file systems in WSL](https://learn.microsoft.com/archive/blogs/wsl/file-system-improvements-to-the-windows-subsystem-for-linux)

The HTTPS-only rule for passkeys, with `localhost` as the exception, is from my own knowledge of the standard.
