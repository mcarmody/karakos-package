---
name: ask-first-changes
description: "What counts as a change to something a doc marks ask-first (such as the principal's Windows scheduled tasks), and how to ask. Use before changing anything marked ask-first."
---

# Ask-first changes

A doc may say to ask first (docs/desktop.md: "Ask before touching any of the principal's" Windows scheduled tasks). Then ask the principal or the second principal. That covers the trigger, action, schedule, enabled state and run-as. Running or ending the task and read-only queries need no ask. This outranks the general permissions to fix and restart. A taskboard row is not permission, and its owner may be an agent. A narrow edit, a backup or a live outage is not permission either. "I only changed X" is the argument this rule exists to stop. Send the exact change and backup path through `bin/ask.py` (ratify or revert). Text the principal if an outage is live. Do not make the change and disclose it afterward. With no answer, change nothing and note the pending ask on the row (N-2026-10-06-006).
