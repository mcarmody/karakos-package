---
name: schedule-oneshot
description: "Arm a one-time command on a reboot-safe systemd user timer, or cancel one. Use when asked to run something once later."
---

# schedule-oneshot / cancel-oneshot

## Scheduling

```bash
bin/schedule-oneshot.sh "LABEL" "WHEN" "COMMAND"

bin/schedule-oneshot.sh "followup-network-scan" "+30min" \
  "$HOME/.karakos/workspace/bin/poke-amos.sh --reply-channel admin 'Check deploy status'"
bin/schedule-oneshot.sh "morning-followup" "2026-02-24 09:00:00" "echo hello"
```

`WHEN` is a systemd calendar spec — an absolute timestamp or a relative
`+Nmin`/`+Nh`. `LABEL` is sanitized into a unit name
(`oneshot-<label>`), so reuse it to identify/cancel the same job later.

Each oneshot is spooled to `data/oneshot-spool/<unit>.oneshot`, with the
**computed absolute fire time**, before scheduling — the durable record that
makes cancellation and reboot-survival possible (see below).

## When the command fails

A command that exits non-zero is reported once. The leg that armed it gets a
silent poke, and `#signals` gets a line only if that poke cannot be sent. The
entry moves to `data/oneshot-spool/failed/` with its error output beside it, and
it never runs again by itself. A command that may fail harmlessly must end in
`|| true`, or it raises a report.

## The weekly usage limit (LEMBAS)

`poke-amos.sh` checks its `--source` against `config/lembas.yaml`. Above 80%
weekly usage, a source not on the `never` list is skipped and only logged to
`logs/lembas-skipped-pokes.jsonl`.

- A reminder, alert or follow-up a principal asked for or approved: pass
  `--source oneshot` or `--source principal-<name>`. Both always run.
- A self-scheduled continuation of open-ended work keeps its own source. It is
  held back above the limit on purpose.

## A line for the morning message

A brief that ends in "put this in the morning message" names the file to write: `state/morning-report-inserts/<label>.md` on the desktop.
The morning report (`bin/prompts/morning-report.md` step 9) reads only that directory.
A note anywhere else, such as `agents/amos/drafts/`, is never read.
The insert says what to include and where its numbers come from.
The brief also names the fallback: if the 7 AM message has already posted, post the line to #admin.
A line appended to another draft file shortly before the message posts is missed.

## Cancelling — two actions, both required

```bash
bin/cancel-oneshot.sh LABEL [LABEL...]
bin/cancel-oneshot.sh --list       # show armed oneshots (user scope)
```

Cancelling a oneshot means **both**: stopping the transient timer, and
removing its spool entry — miss the second step and
`bin/oneshot-replay.sh` (which runs `@reboot`) re-arms it at the next
reboot, firing it immediately if the deadline already passed.

## Traps

- **These timers live in the USER systemd scope**, because
  `schedule-oneshot.sh` arms them with `systemd-run --user`. A bare
  `systemctl stop oneshot-X.timer` from a non-login shell targets the
  SYSTEM scope where the unit doesn't exist — it fails with "Interactive
  authentication required," silently if stderr is suppressed. Worse: the
  obvious verification, `systemctl list-timers | grep X`, also reads the
  system scope and comes back empty, which *reads as proof the cancel
  worked* when it didn't. Two oneshots were "cancelled" this way in one
  afternoon (2026-07-24); both stayed armed and one fired and re-ran
  already-finished work. **Always use `cancel-oneshot.sh`, never a bare
  `systemctl` call**, for anything scheduled this way.
- **Transient timers die on reboot** (they live in `/run`) — that's why the
  spool file exists at all. `oneshot-replay.sh` (via `@reboot` in
  `config/crontab.known-good`) re-schedules survivors from the spool and
  fires any whose deadline already passed while the box was down.
- `ONESHOT_DRYRUN=1` writes the spool entry but skips the actual
  `systemd-run` call — useful for testing the labeling/spool path without
  really arming anything.
- Building block for `restart-after-turn.sh`, which schedules a deferred
  `systemctl restart` this same way.
