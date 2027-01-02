---
name: watch-work
description: "Arm a wake that lives outside the session before leaving work to run: a queued build, a long job, overnight orders. Use whenever work must be acted on when it finishes and no principal is watching."
---

# Watch work

A session can reset, sleep or lose its timers at any time. `CronCreate`,
`ScheduleWakeup`, a background `bin/wait-for.sh` and a subagent's notice all
die with it. They are conveniences. The wake that counts runs on the host and
pokes the session from outside. Arm it in the same turn the work starts.

History: an in-session check-in once stopped overnight and a finished build
sat unreviewed for 11 hours.

## Which wake

- **One queued build:** `bin/watch-build-then-poke.sh`. It pokes once when
  the row leaves pending and in-flight, and also when the row never appears
  or the queue cannot be read.

  ```bash
  systemd-run --user --unit="watch-build-${QID#build-}" \
      --setenv=WATCH_BUILD_REPLY_CHANNEL=<channel id> \
      "$HOME/.karakos/workspace/bin/watch-build-then-poke.sh" "$QID" "<what to do when it ends>"
  ```

  From a per-channel session (#mythos-engine, #eregion, #job-search) the
  `--setenv` line is required: without it the poke lands silently in the
  primary session. From the primary session leave it out.
  From another shard (amos-shared and the like) add
  `--setenv=WATCH_BUILD_AGENT=<shard>`: without it the wake goes to `amos`.
- **A chain of builds, or anything that needs a look every so often:** a
  systemd user timer that runs a small check script. The script exits 0
  silently when there is nothing to act on and pokes when there is. Model:
  `scratch/myth-refactor/wake/check.sh` with unit `pelennor-wake.timer`.

  ```bash
  systemd-run --user --unit=<name>-wake --on-calendar='*:07,37' \
      --timer-property=Persistent=true <path to check.sh>
  ```
- **One moment in time** (a deadline, a retry at 09:00): `schedule-oneshot`.
- **A detached job of your own** (`systemd-run --user --unit=<job>`): end its
  script with the poke, as `scratch/myth-510/rev2/notify-when-done.sh` does.

## Rules

- The poke goes through `bin/poke-amos.sh --agent amos --source harness
  --reply-channel <channel id> --file <wake.md>`. Prose goes in the file.
- The wake file says what finished, where its output is and what to do next.
  A session that wakes with no memory must be able to act on it alone.
- Check the route once with `--dry-run`. Never send a test poke.
- Prefix `systemctl --user` and `systemd-run --user` with
  `XDG_RUNTIME_DIR=/run/user/<uid> DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/<uid>/bus`.
- Poke only on something to act on. A wake that fires every half hour with
  nothing to report trains everyone to ignore it.
- Above 80% weekly usage `poke-amos.sh` skips sources that are not on the
  `never` list in `config/lembas.yaml`. Work a principal ordered uses
  `--source harness`, `oneshot` or `principal-<name>`.
- Say in the reply that a host wake is armed, with its unit name.
- Remove a recurring timer when the work ends:
  `systemctl --user stop <name>-wake.timer`.
