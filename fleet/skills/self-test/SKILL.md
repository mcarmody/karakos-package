---
name: self-test
description: "Probe every feature in the Sirannon inventory, side-effect free, with a quick static mode. Use when asked to run self-test or check everything still works."
---

# self-test

`bin/self-test` loads `docs/sirannon/inventory.yaml` at run time, so a new inventory entry is tested on the next run with no code change. It also cross-checks the ANDURIL tables and the live tree and reports anything that maps to no entry as UNMAPPED. Full guide: `docs/self-test.md`.

## Run it

```
bin/self-test --quick                       # static probes only: no network, no ssh, no pytest (about 100 s on the Pi)
bin/self-test                               # full run, including crontab, heartbeats, units, health URLs, scoped pytest
bin/self-test --area hooks                  # a la carte
bin/self-test --id claude-agent-server,restart-helpers-generic
bin/self-test --home mod:osgiliath --kind syntax
bin/self-test --grep "agent server"
bin/self-test --failed-last                 # rerun what FAILed last time
bin/self-test --list --area skills          # what would run, no probes
bin/self-test --post                        # also send ONE summary embed to #signals (the only allowlisted channel)
```

Exit 0 only when there is no FAIL and no UNMAPPED. Reports: `logs/self-test/<UTC ts>.json` and `logs/self-test/latest.json`.

## Rules

- A default run posts nothing anywhere. `--post` is the only send, and only to channels in `config/self-test-channels.json`.
- Run it on the Pi with `--jobs 4` or lower; the Pi runs the household. Never wrap it in a loop.
- Every line names the entry id and its feature. Quote both when you report a finding.
- Read the report's `output_tail` for what a probe checked before calling a FAIL real.
- iMessage bridge reachability is never a finding. Do not report it.
