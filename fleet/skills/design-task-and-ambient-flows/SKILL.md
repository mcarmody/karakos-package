---
name: design-task-and-ambient-flows
description: Design task-focused flows (step-by-step cooking mode, calendars, checklists) and calm ambient displays (watch faces, glance headers, countertop modes). Use when designing culinary views, day timelines, to-do/grocery lists, or constrained glanceable surfaces.
---

# Task Flows & Ambient Calm

Smart-home toggles are only half of household design. People also cook with messy hands, check overlapping family calendars, work through groceries, and glance at a watch or countertop screen for one answer.

## Active Kitchen & Cook Mode (NYT Cooking / Crouton / Mela)

Cooking screens fail when they behave like blog articles. Once the user enters Cook Mode, design for **2–3 feet of counter distance** and **wet or flour-dusted fingers**:
- **Distraction elimination:** hide site chrome, navigation bars, and editorial backstories; show a slim progress strip (`Step 2 of 5`) and keep the screen awake (`WakeLock` / `isIdleTimerDisabled`).
- **One step at counter scale:** render the active instruction at `20–24px` (`>= 1.35rem`) serif/sans with `1.45` leading and `<= 65ch` measure.
- **Contextual parity inside the step:** embed exact ingredient quantities directly inside the step (`¾ cup dry cider`, `2 quartered fennel bulbs`) with subtle pill highlights that wrap naturally (`box-decoration-break: clone`), and turn durations into persistent, tappable `>= 48px` timer chips right beneath the text—never forcing a scroll back to the ingredient list.
- **Oversized thumb-arc navigation:** pin `← Back` and primary `Next step →` controls at the bottom dock at `>= 56px` height (`>= 72px` wide) so an imprecise knuckle tap succeeds on the first try.

## Three density models for schedules & tasks

Choose the layout model that matches the user's question rather than forcing one generic card list:
1. **Calm spatial notepad (Things 3):** generous row breathing room (`>= 48–52px` rows), strong section headings (`Today`, `This Evening`), tactile checkboxes, and **deferred metadata** (keep notes, tags, and edit pickers collapsed until tapped).
2. **Dense time-blocking grid (Notion Calendar):** thin hairline hour rules and color-coded blocks when overlapping schedules and open gaps across people are the primary question.
3. **Feature cockpit (Fantastical):** combined summary strip + chronological list + quick entry, strictly capped so status icons don't overcrowd `390px` rows.
- **List-first rule:** active tasks and groceries always appear immediately above the fold; place creation behind a `+ Add` header trigger rather than pinning a multi-field form above the list.

## Calm & ambient glance displays (Apple Watch / Countertop / Today)

- **One primary answer per glance:** on Watch (`40–45mm`) and lock/countertop widgets, show a single full-width high-contrast card (`Fan 100%`, `Dinner · 6:00 PM`) with at most one secondary action.
- **Zero promotional or welcome boilerplate:** never place an onboarding/welcome banner above live household rooms or schedules on mobile (a real defect seen in Home Assistant Demo pushing primary rooms below the fold).
- **Calm Technology transitions:** keep background states quiet (`muted ink`, hollow outlines) and surface gentle warmth or amber focus only when attention or action is genuinely timely (`Start by 4:30 PM`).
