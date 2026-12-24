---
name: deliver-research-report
description: "Deliver an Argus report: Gmail draft, send, archive, in that order. Use when an Argus report is ready to email or a send is retried."
allowed-tools: [Bash]
---

1. Before creating the draft, remove any pre-existing report/summary file for this exact brief slug+date if this is a retry — a stale file from a prior failed attempt must never be mistaken for this attempt's output.
2. Create the Gmail draft. Do not extract the draft ID via command substitution alone — read it back from the API response object.
3. If draft ID extraction fails, stop and report the raw API response (do not discard stderr) — do not proceed to send.
4. Send using the confirmed draft ID as a separate step from creation.
5. Read back send confirmation via `gmail search` for the sent message before archiving.
6. Archive the source brief ONLY after step 5 confirms the email actually left.
