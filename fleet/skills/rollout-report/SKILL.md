---
name: rollout-report
description: "Report a rollout or merged fix: date each host from its record, prove the host runs the commit, check every done condition. Use before calling anything live."
---

# Rollout reports

When a principal names a done condition ("live everywhere", "all four"), check each part against live state. Each needs a logged live run and the config that routes it. If any part is open, the headline says so. A caveat lower down does not rescue it (history 11).

Reporting a merged fix: find the host that runs it (`rg` the caller or cron entry). Check that host has the commit (`git log`, `ssh pi`). Never write "I have not confirmed which host" when one `rg` or `git log` answers it. Never write "I have not checked whether the Pi pulled" for the same reason. List as unchecked only what you cannot run (N-2026-10-19-047). After ssh to the Pi, write "I ran X there and changed nothing", never "I didn't touch the Pi" (N-2026-10-28-063).

In a rollout report, date each leg or host from its own record. A batch's timestamp covers only the units it named. Never write "all N, today" from one batch (history 13). Each unit's state comes from its own registry flag, and every line of the report agrees with it. Quote times from their record (history 14). Restate a question from the message that asked it (history 16). Date a rule from its commit (`git log -1 --format=%cI <sha>`), never from the incident that prompted it. If only proposed, say so (N-2026-10-10-104).
