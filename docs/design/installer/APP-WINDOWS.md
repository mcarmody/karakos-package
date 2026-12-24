# The Mac and Windows app windows: copy, sizes and behaviour

For the builders of `desktop/macos/` and `desktop/windows/`. The drawings are in
[`shots/`](shots/); [`native.html`](native.html) draws them. `render.py` fails when a
word in a drawing is missing here. The numbers in the examples (16 GB, 212 GB, 8, macOS 12.7)
are read from the computer at run time.

The browser pages in `wizard/` ask every question about Karakos itself. These windows do
three things only: choose the size of the machine, show the installation, and give a way back.

## Shared rules

- **One window, one state at a time.** The band at the top never changes size.
- **The mark is the state.** Its six rays fill left to right: none before the start, two while the
  machine is made, three while the browser questions are open, six when Karakos runs. While something
  works, the next ray fades between `#6D5235` and `#FFC67F` over 2.2 s. With reduced motion on, it stays at `#B98A52`.
- **Words say it too.** No state depends on colour or on the mark.
- **Path data:** `mark()` in `wizard/js/dom.js`, view box 40 50 1746 1134. Draw it as a vector, not as a bitmap.
- **Colours of the band:** ground `#1D1612`; a radial glow of `#E0A35C` from 50 to 0 percent, centred at 88 percent
  of the width and 20 percent above the top edge; text `#F2E3D1`; mark `#E0A35C`; ray off `#6D5235`; ray on `#FFC67F`.
- **Everything below the band uses the system's own controls, fonts and colours.** Do not draw custom buttons.
- **`percent` is null:** show the system's indeterminate bar. Do not invent a number.
- **Progress list:** one line for each step the script reports, newest last. Finished steps stay, with a check. Show the last three.
- **Show details** opens a read-only text area with the raw lines under the list, and the window grows by 160. It never holds a secret.
- **Closing the window** during an installation asks the Stop question. In every other state it just closes.
- **Dynamic text:** messages from the script are shown as they come, in place of the example sentence in `failed` and `unsupported`.

### From the script to the state

| What the script says | State |
|---|---|
| `status` is `absent` | `size` |
| `create` runs | `progress` |
| `create` ends 0 and `setup_done` is false | open the setup address in the browser, then `browser` |
| `setup_done` becomes true (ask `status --json` every 3 s) | `done` |
| exit 1 or 5 | `failed` |
| exit 3 (Windows) | `restart` |
| exit 4 | `unsupported`, or `taken` on Windows when the name is in use |
| opened again, `setup_done` false | `browser`, and start the machine first when it is stopped |
| opened again, `setup_done` true | no window: start the machine when it is stopped, then open the dashboard |

## The first time the app opens

The app is not signed, so the system warns once. This copy goes on the download page and in the README, next to the download.

**Mac**
1. Open Karakos. macOS says it cannot check the app. Choose Done.
2. Open System Settings, then Privacy & Security. Scroll down to the line about Karakos and choose Open Anyway.
3. Choose Open, and confirm with your password or Touch ID.

> macOS asks this once, because Karakos is not registered with Apple.

**Windows**
1. Open KarakosSetup.exe. A blue window says "Windows protected your PC".
2. Choose More info, then Run anyway.

> Windows asks this because it has not seen this file often. Download it only from the Karakos page.

## Mac: `Karakos.app`

### Sizes (points)

| Part | Value |
|---|---|
| Window | 520 wide. 440 tall in `size`, 344 in every other state. Not resizable. The height changes with the standard window animation, and the top edge stays in place |
| Style | titled, closable, miniaturizable, full-size content view, transparent title bar, hidden title; window title "Karakos" for Mission Control and VoiceOver |
| Band | 96 tall, under the title bar. Mark 74 wide, 28 from the left, vertical centre at 60. The word Karakos at 20 semibold, 16 to the right of the mark |
| Content | padding 18 top, 24 right, 20 bottom, 28 left |
| Heading | 17 semibold, line 22 |
| Text | 13 regular, line 18, `secondaryLabelColor`, 4 below the heading |
| Form box | 12 below the text; system grouped box; rows at least 40 tall; label 13 medium, help 11 |
| Slider | 130 wide, whole GB, from 3 to three quarters of the Mac's memory; value 36 wide, right-aligned, tabular digits |
| Bar | 18 below the text; list 14 below the bar, 9 between lines |
| Buttons | 28 tall, at least 84 wide, 10 apart, bottom right. The main one is rightmost and answers Return; Cancel answers Escape |
| Alert | the system alert (`NSAlert`), attached to the window |

Both appearances: use `windowBackgroundColor`, `labelColor`, `secondaryLabelColor`, `controlAccentColor`. The drawings show blue because that is the system's default accent.

Limits: memory 3 GB or more; disk 20 to the free space less 10, in steps of 5; processors 1 to the Mac's count.
The start values come from the script's own defaults, so the window and the command line agree.

### Copy

| State | Heading | Text | Buttons |
|---|---|---|---|
| `size` | Install Karakos on this Mac | Karakos runs in a private Linux machine of its own, apart from your files. Choose how much of this Mac it may use. | Install |
| `progress` | Installing Karakos | Keep this Mac awake and online. When this part is done, your browser opens for the questions. | Show details · Cancel |
| `cancel` | Stop installing? | What is already downloaded stays, so the next try starts from here. | Stop · Keep installing (main) |
| `browser` | Go on in your browser | Setup is open in your browser. Give Karakos a name, sign in to Claude and connect Discord there. This window waits for you. | Open setup again |
| `done` | Karakos is running | It starts by itself when you log in. Find it in the menu bar at the top of the screen. | Close · Open dashboard (main) |
| `failed` | The installation stopped | The Ubuntu download did not finish. Check the internet connection, then try again. Finished steps are kept. | Copy details · Try again (main) |
| `unsupported` | This Mac cannot run Karakos | Karakos needs macOS 13 or later. This Mac has macOS 12.7. Update macOS in System Settings, then open Karakos again. | Quit · Open System Settings (main) |
| `uninstall` | Uninstall Karakos? | This deletes the Karakos machine with its settings, its memory and its conversations. It cannot be undone. Your Discord messages and your other files stay. | Cancel · Uninstall (red, off until the word matches) |
| `removing` | Uninstalling Karakos | This takes a minute. Keep this window open. | none |
| `gone` | Karakos is uninstalled | You can now move the Karakos app to the Trash. The bot still exists in Discord; delete it on the Discord developer page if you no longer want it. | Quit |

Form in `size`:

| Label | Value | Help |
|---|---|---|
| Memory | 4 GB | This Mac has 16 GB. More memory lets more agents work at once. |
| Disk | 30 GB | 212 GB is free. It takes this space only as it fills. |
| Processors | 2 | This Mac has 8. |
| Reach Karakos from other devices at home | off | Other devices on your network can open the dashboard. They still need its password. |

- Progress lines in the drawing: "Karakos files downloaded and checked", "Private Linux machine made", "Installing the parts Karakos needs". The script's `text` replaces them.
- `browser` shows a small spinner with "Waiting for setup to finish".
- `removing` shows a small spinner with "Deleting the Karakos machine".
- `failed` shows the last raw line in a box, for example `download: connection closed after 212 MB of 598 MB`.
- `uninstall` has a text field, 220 wide, under "Type karakos to confirm". Capital letters and spaces around the word are accepted.

## Windows: `KarakosSetup.exe`

### Sizes (pixels at 96 dpi)

| Part | Value |
|---|---|
| Window | client area 560 wide; 440 tall in `size` and `limit`, 328 in every other state. `FixedSingle`, no maximize box, centred; title "Karakos" with the icon |
| Scaling | `PerMonitorV2` in the manifest, `AutoScaleMode.Dpi`; check at 100, 150 and 200 percent |
| Font | Segoe UI 9 pt; heading Segoe UI Semibold 14 pt; the band's word 15 pt semibold |
| Band | 72 tall, a panel painted with GDI+ (anti-aliased paths). Mark 72 wide, 24 from the left; the word 16 to its right |
| Content | 24 left and right, 18 below the band; text 4 below the heading; form 14 below the text, 14 between groups |
| Bar | the system `ProgressBar`, 15 tall, `Marquee` when the percent is null; list 14 below, 8 between lines |
| Button strip | 56 tall, `SystemColors.Control`, a 1 px line on top. Buttons 28 tall, at least 92 wide, 8 apart, right-aligned; the main one is first and is the `AcceptButton`; Cancel is the `CancelButton` |

Colours come from `SystemColors`, so High Contrast works. .NET Framework 4.8 has no dark controls: the window stays light. In High Contrast, leave the band's glow out and paint the mark in `WindowText`.

### Copy

| State | Heading | Text | Buttons |
|---|---|---|---|
| `size`, `limit` | Install Karakos on this PC | Karakos runs in a private Linux machine of its own, apart from your files. It uses a part of Windows called WSL. | Install · Cancel |
| `wslconfig` | Change a setting for all Linux apps? | Windows keeps one limit for every Linux app on this PC, not one for each. Karakos will add these lines to the file .wslconfig and keep a copy of the old file. | Change it · Leave it as it is |
| `admin` | Windows needs a part it does not have yet | Karakos will turn on WSL, which comes from Microsoft. Windows asks for permission first. After this, the PC may need a restart. | Continue (with the shield) · Cancel |
| `progress` | Installing Karakos | Keep this PC awake and online. When this part is done, your browser opens for the questions. | Show details · Cancel |
| `restart` | Restart this PC to go on | WSL is installed and needs one restart. Save your work first. After you sign in again, this window opens by itself and goes on from here. | Restart now · Later |
| `starting` | Starting Karakos | This takes a few seconds. | none; a `Marquee` bar. Only when an existing machine is stopped |
| `resumed` | Welcome back | The restart is done. Karakos goes on where it stopped. | Show details · Cancel |
| `cancel` | Stop installing? | What is already downloaded stays, so the next try starts from here. | Keep installing · Stop |
| `browser` | Go on in your browser | Setup is open in your browser. Give Karakos a name, sign in to Claude and connect Discord there. This window waits for you. | Open setup again |
| `done` | Karakos is running | It starts by itself when you sign in to Windows. Find it by the clock, at the right end of the taskbar. | Open dashboard · Close |
| `failed` | The installation stopped | The Ubuntu download did not finish. Check the internet connection, then try again. Finished steps are kept. | Try again · Copy details |
| `unsupported` | This PC cannot run Karakos yet | Virtualization is turned off in this PC's firmware settings. The PC maker's support page says how to turn it on. Then open KarakosSetup again. | Open Microsoft's guide · Close |
| `taken` | Another Linux machine is called karakos | This installer did not make it, so nothing was changed. Karakos needs that name. If you no longer need the other machine, remove it, then open KarakosSetup again. | Close |
| `uninstall` | Uninstall Karakos? | This deletes the Karakos machine with its settings, its memory and its conversations. It cannot be undone. WSL, your Discord messages and your other files stay. | Uninstall (off until the word matches) · Cancel |
| `removing` | Uninstalling Karakos | This takes a minute. Keep this window open. | none |
| `gone` | Karakos is uninstalled | You can now delete KarakosSetup.exe. The bot still exists in Discord; delete it on the Discord developer page if you no longer want it. | Close |

Form:

| Label | Control | Help |
|---|---|---|
| Memory | "Let Windows share memory as needed (recommended)", or "Set a limit" | Without a limit, Windows gives Linux up to half of this PC's 16 GB. |
| under "Set a limit" | 6 "GB of memory", 2 "processors" | The limit counts for every Linux app on this PC. You see the change before it is saved. |
| Disk | 30 GB | 212 GB is free on C:. |
| Reach Karakos from other devices at home | off | Changes a network setting for every Linux app on this PC. You see it before it is saved. |

**Why Windows asks differently from the Mac.** In WSL, memory, processors and the network mode belong to all
Linux distributions together (`.wslconfig`; see
[Microsoft's page](https://learn.microsoft.com/windows/wsl/wsl-config)). A plain "4 GB" box would look like a setting for Karakos alone.
So the first choice changes nothing, and any other choice goes through `wslconfig`, which shows the exact lines:

```
[wsl2]
memory=6GB
processors=2
```

With the network box on, the line is `networkingMode=mirrored`, alone or with the others. "The change starts the next time Linux restarts." stays under the box.
"Leave it as it is" goes on without the change.

- `resumed` starts with the lines "WSL is ready" and "Downloading Ubuntu". Show it for the first run after the restart, then use `progress`.
- "Later" closes the window. The RunOnce entry stays, so the window opens at the next sign-in, whenever that is.
- `browser`, `removing`, `failed` and `uninstall` have the same extra parts as on the Mac.

## Menu bar and tray

The menu bar item is a template image, 18 points tall. The tray icon is an `.ico` with 16, 20, 24 and 32 pixel sizes; use `#96500F` on a light taskbar and `#FFC67F` on a dark one (`SystemUsesLightTheme`).
At this size only the two long rays stay crisp, so: **two rays when Karakos runs, none in every other state**. Stopped is also dimmed (55 percent on the Mac, `#6B6B6B` on Windows). Not answering adds a red badge with an exclamation mark, 11 wide, top right.

| State | First line (not clickable) | Items |
|---|---|---|
| running | Karakos is running | Open dashboard · Stop · Uninstall… |
| stopped | Karakos is stopped | Start · Uninstall… |
| starting | Karakos is starting… | Stop · Uninstall… |
| setup not finished | Setup is not finished | Open setup · Stop · Uninstall… |
| no answer | Karakos is not answering | Try again · Stop · Uninstall… |

- The last item is "Quit menu bar icon" on the Mac and "Close this icon" on Windows. It hides the icon and leaves Karakos running, which is why it does not say only Quit.
- The first line is also the tooltip and the accessibility label.
- On Windows a double-click does the bold item: Open dashboard, Open setup or Try again. A left click opens the menu, as a right click does.
- Stop needs no question: Start undoes it. Uninstall… opens the `uninstall` window.
- "No answer" means `state` is `running` and the dashboard address has not answered for 30 s.
