# Idle-timeout deployment

`amos_supervisor.py --idle-timeout-minutes` (or the `idle_timeout_minutes`
field in `data/shards.json`) makes a leg tear its own tmux session down and
exit `IDLE_TIMEOUT_EXIT_CODE` (42) after N idle minutes with an empty queue
and no in-flight turn or batch job. See the "idle-timeout teardown" section
in `projects/pty-supervisor/amos_supervisor.py` for the mechanism.

**Merging that code changes nothing in production by itself.** Every leg's
live systemd unit was `Restart=always`, which restarts on *any* exit code —
so until the two steps below are done for a leg, its idle-timeout teardown
(even once turned on in `data/shards.json`) just gets immediately restarted,
same as a crash would. (Since the 2026-09-04 systemd-watchdog rollout the
checked-in unit files carry `Restart=on-failure` and
`RestartPreventExitStatus=42` inline, so once a leg runs the new unit file
step 1 below is already satisfied and the drop-in is a harmless duplicate;
step 2 — the `data/shards.json` setting — is still the switch.) This is deliberate: a two-step, explicit activation
per leg, not a side effect of merging this branch.

## Per-leg activation

For each leg you want to actually idle out (e.g. `amos-crab`):

1. **Install the drop-in** so systemd treats exit 42 as "stopped on purpose,"
   not a crash to restart:

   ```
   sudo mkdir -p /etc/systemd/system/amos-crab-pty-supervisor.service.d
   sudo cp services/units/amos-crab-idle-timeout.conf \
       /etc/systemd/system/amos-crab-pty-supervisor.service.d/
   sudo systemctl daemon-reload
   ```

2. **Set the timeout** in `data/shards.json` for that leg
   (`"idle_timeout_minutes": 20`, or whatever window is wanted — see the
   registry's own `_doc` block for the field's semantics).

3. **Restart the leg once** to load both the new code and the new config.
   Per CLAUDE.md's supervisor-restart-semantics rule, do this schedule-
   detached, never synchronously from inside the leg itself, flags before
   the command:

   ```
   sudo systemd-run --on-active=25s --unit=amos-crab-idle-restart \
       systemctl restart amos-crab-pty-supervisor.service
   ```

## Waking a torn-down leg

`bin/hive-wake-watcher.py` is the other half — it polls for queued messages
against legs that have `idle_timeout_minutes` set, and `systemctl start`s
the unit (plus a one-time cold-start Discord notice) when it finds one
that's gone quiet with work waiting. It's a cheap, cron-like poller, not a
hive leg itself (no persona, no Claude Code process, no singleton lock).
Unit file: `services/hive-wake-watcher/hive-wake-watcher.service` — not
installed by this change:

```
sudo cp services/hive-wake-watcher/hive-wake-watcher.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hive-wake-watcher.service
```

The host user needs permission to `systemctl start` the units it wakes.

## Rollback

Removing the drop-in directory and restarting the unit restores the
original `Restart=always`-restarts-on-anything behavior; setting
`idle_timeout_minutes` back to `null` in `data/shards.json` (then
restarting) disables teardown without touching the unit at all.

## Legs in scope for this task

`amos` (primary), `amos-crab`, `amos-shared` — per
specs/2026-08-17-amos-hive-mind.md. `amos` ships with `idle_timeout_minutes`
left `null` (off) in `data/shards.json`, matching the spec's explicit
"default off for amos." The retired legs were out of
scope for this build and untouched.
