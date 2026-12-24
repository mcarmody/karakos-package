---
name: crontab-verify
description: "Diff the live crontab against config/crontab.known-good and classify each delta. Use when asked if the crontab is right or a cron job looks missing."
allowed-tools: [Bash]
---

Mnemosyne friction-proposals-2026-08-18, SKILL-1. the old kerberos.sh script (since
removed) only checked a hand-maintained label-presence array, not a real diff — so every
session that needs the actual answer re-derives it by hand (seven times
across six sessions in 30 days; one session burned three consecutive turns
hand-writing the exact classification this script does).

1. Run `bin/crontab-verify.sh`. It detects the host it runs on: on the Pi it compares against `config/crontab.pi.known-good`, anywhere else against `config/crontab.known-good`. `--host pi` on the Pi is the same as no flag; `--host pi` from the desktop reads the Pi over `ssh pi`; `--host desktop` on the Pi is refused (exit 2), run it on the desktop. Exit 0 = clean (every delta is accounted-for
   noise, a documented removal, or an expired one-shot). Exit 1 = real
   drift — read the printed lines, it names the label and the raw content.
2. `bin/crontab-verify.sh --explain` prints every delta with its
   classification regardless of exit code, including the ones that were
   fine — useful when you want to see the reasoning, not just the verdict.
3. Once real drift is confirmed legitimate (a job you meant to add/change,
   not an accident), run `bin/crontab-verify.sh --adopt` — writes the live
   crontab over the snapshot and `git add`s it. `--adopt` adopts the detected host's crontab into that host's snapshot. Commit is still yours to
   make.
4. Never hand-edit `config/crontab.known-good` to make a diff go away.
   `--adopt` exists so the snapshot always comes from the crontab that's
   actually live, not from someone's memory of it.

Classification is mechanical, not semantic — it does not know *why* a job
changed, only shape:
- blank/whitespace-only delta → noise
- a comment block containing `REMOVED <date> per <who>`, gone from live,
  still in the snapshot → correct removal (that convention is already in
  use; see an existing block in the snapshot for the exact format)
- a single job line whose day-of-month and month are both literal (not
  `*`) and whose date this year has already passed → expired one-shot
  (it will still fire again next year — this classifies current
  irrelevance, not permanent death; re-check if the same job keeps
  showing up expired across multiple months)
- a drift-looking block whose job lines all appear the same number of times
  on both sides (the job only moved, or comments were reflowed around it)
  → reordered (noise)
- anything else → real drift, printed in full
