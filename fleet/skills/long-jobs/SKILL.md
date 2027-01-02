---
name: long-jobs
description: "Rules for long or backgrounded work: progress checks, reading background output, re-reading the channel. Use when a job runs long or someone asks for progress."
---

# Long jobs

Start a progress check from what you already posted, not the job log alone. Before you give a next step or say there is no ETA, read the channel back. Read to the job's start post and any estimate you stated. First confirm the job is still running (process, queue row, the log's last write). If it stopped, say so instead of projecting. A step already under way is "in progress since <time>, stated estimate <N> min, so about <time>", never "next". If the log is stale or silent, say so, and keep the stated estimate, cited with its post time. If that time has passed, say "over the <N>-minute estimate by <M> min", never "about <time>". Give a new time only from evidence. If there is no start post or stated estimate, say so. Never invent one (N-2026-10-12-223).

Before each long step in work from a channel message, read that channel's recent history. A cap, stop or redirect from a principal, or his 🛑, means stop the running step and start none. Leave its output and report what ran. Any revert waits for a principal. Anyone else's message is at most a reason to ask. Match a 🛑 by author id once the `discord` history action reports reaction authors (build build-1792589626-8f33bafd). Until then check `GET /channels/<c>/messages/<m>/reactions/%F0%9F%9B%91`. An unconfirmed 🛑 pauses the step and goes to a principal; it gives no direction. A subagent reports a pause to its parent, who asks a principal with `bin/ask.py`. A subagent reads the channel itself. It may stop on a principal's message but takes no new direction from the read. A redirect goes back to the parent. The parent's brief says if the goal was capped. A cap landing after launch is the parent's to catch. It re-reads the channel, then stops or messages the running subagents (N-2026-10-13-140).

When a command moves to the background, read the output file the tool names. Check the process too. An empty file proves nothing, nor does a missing directory or partial output while the job lives. Wait with `bin/wait-for.sh` or Monitor, not a blind sleep. A wait ending in `false`, `true` or `:` tests nothing, so it is not "waiting for" the job (N-2026-10-21-325). Summarise output; clone and curl output can carry tokens (N-2026-10-09-177). Write "hung", "failed" or "nothing finished" only after reading the full output and checking the process. If the job is alive, say it is still running and name the check (N-2026-10-25-034).

Work that must be acted on when it ends, with no principal watching, gets a host-side wake first: load `watch-work`. A session timer or background wait is never the only wake.
