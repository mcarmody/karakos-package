---
name: design-typography-and-rhythm
description: Structure typographic scale, reading measure, baseline rhythm, optical alignment, fraction and tabular-number precision, and editorial whitespace hierarchy across web and native screens. Use when laying out text-heavy pages, recipes, schedules, headers, or dense instrument labels.
---

# Typography & Vertical Rhythm

Typography is the structural skeleton of an interface. Before drawing a card border or background tint, establish hierarchy with scale, weight, measure, and vertical rhythm.

## Measure & scale (Bringhurst & GOV.UK discipline)

- **Optimal line length (`45–75ch`):** constrain prose, instructions, and editorial decks to `max-width: 65ch` on wide screens. Unconstrained full-width paragraphs exhaust the eye on line returns; sub-`35ch` columns force jagged wrapping.
- **Modular scale:** pick a deliberate ratio (`1.2–1.25` for dense controls and dashboards; `1.333–1.5` for editorial headings) rather than arbitrary pixel jumps. Never drop body copy below `15–16px` (`17pt` iOS default) or secondary captions below `11–12px`.
- **Vertical rhythm (`4px / 8px` grid):** align paddings, gaps, and line-heights to a consistent `4px` / `8px` cadence (`1.45–1.55` leading for prose, `1.15–1.25` for display headings).
- **Avoid ultralight weights:** at mobile sizes (`<= 16px`) and in dark mode, `100–300` weights break up against pixel grids; stick to `400`, `500`, `600`, and `700`.

## Editorial hierarchy without card boxes

- **Scale + rule + whitespace (NYT Cooking / Things 3 pattern):** do not default to wrapping every section in rounded cards. A strong display title, concise muted deck, inline metadata row, and a crisp `1px–2px` horizontal rule establish clearer hierarchy with higher data-ink efficiency.
- **Two-tone lead contrast (Linear pattern):** pair a high-contrast primary clause (`--ink`) directly with a muted elaboration clause (`--ink-2`) in the same block so a `0.5s` scan captures the hook without extra subheaders.
- **Tracked small-caps eyebrows:** use `0.72–0.78rem`, `font-weight: 600–700`, `letter-spacing: 0.06–0.10em`, uppercase for category/room tags above a serif or bold title.

## Optical vs. geometric alignment

- **Trust the eye over bounding boxes:** cap-height, ascenders, descenders, and curved bowls (`O`, `C`) sit unevenly inside raw CSS flex boxes. Visually center icons beside text by nudging `1–2px` toward cap-height center, and use hanging alignment (`margin-left: -0.05em` or `hanging-punctuation`) on display quotes and bullets.
- **Keep short status badges single-line:** give compact status pills `white-space: nowrap`, while allowing multi-word prose tags (`inline-qty` inside steps) to wrap cleanly with `box-decoration-break: clone` so large text never clips off the viewport edge.

## Numeric, culinary & instrument precision

- **Tabular alignment (`font-variant-numeric: tabular-nums`):** mandatory on every temperature, wattage, price, timer, clock, and table column so digits never jitter during live updates.
- **Culinary fractions & units:** set `diagonal-fractions` or Unicode vulgar fractions (`1½`, `¾`) with a fixed-width quantity column (`min-width: 7.5ch; white-space: nowrap`) so `1½ tbsp` never splits across lines or blurs into `1 1/2`.
- **Two-system pairing:** on the web hub use Source Sans 3 for all interface text, with Lora only for the Day page's story lines (merged Lamplight, 2026-12-27); in native apps use `SF Pro` or the system sans for body/controls, and monospaced small-caps (`SF Mono` / `StageKey`) for hardware instrumentation.
