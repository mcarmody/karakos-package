---
name: cause-analysis
description: "Rules for claims of cause and absence: causes hold for every row and precede effects; missing output checked at the file. Use before naming a cause or saying X did not happen."
---

# Cause analysis

A headline claim of cause or origin must hold for every row under it. Check the earliest row first. The evidence behind the cause (a node, a log line, an event) can start after the first outage. In that case the claim covers only the rows it spans. Say "the N outages from HH:MM on" and name the ones with no evidence, or drop the claim. Never headline a cause your own timeline contradicts (N-2026-10-25-086).

A cause precedes its effect. Compare the event's timestamp with the miss, using the journal gap, not `uptime -s`. An unexplained missed-cron or stale-heartbeat item is not `not-needed`. Find what stopped the run (`journalctl --list-boots`) or say "cause unknown". "The job isn't broken" is not a root cause (N-2026-10-28-152).

A failing signal is not parked after one search. "No log trail found" needs three looks first. Read its taskboard/MAZARBUL text; run `git log -S` and `rg` on its code path; read current and rotated `logs/`. Then say what you checked. If it stays parked, name the one fact that would unpark it (N-2026-10-19-195).

"X never landed" and "I haven't looked into why" are not findings. Check the file (`ls`, `git log --follow -- <path>`), not a commit subject. If it is missing, find the cause first: cron line, wrapper log, heartbeat (N-2026-10-11-052).

A missing log line proves only that your grep found nothing. Before saying an event did not happen, check its own record (process start, log mtime). Then check the thread. If you did not check, say what you saw, not what it implies (N-2026-10-12-151).

Before saying a `/clear` or respawn never reached an agent, run `$HOME/.karakos/workspace/bin/clear-trace.sh <agent>`. It reads every record in one pass (host reset log, respawn-request file, relay, server, Discord witness; herald's also on the Pi). The reset record is in `logs/karakos-host/<agent>.log`, not the relay or server log (N-2026-11-01-180).

A verdict or QA report names a cause only after you tested it, or it says "cause not determined". "Suspected cause", "I believe" and "likely" are not findings. Before writing one, spend one check on it: read the code path the failing call hits (the 503 message string, `rg` it) or repeat the run with the suspected factor changed (for a UI defect, the same screenshot at a fixed viewport, no resize); these are examples, and any check you use must be able to falsify the claim. Report the result of that check, or list the cause under "not determined" with the one step that would settle it (N-2026-10-31-081).
