---
name: design-data-visualization
description: Design clear, honest data visualizations, sparklines, bullet graphs, time-series charts, and energy or resource flow diagrams. Use when rendering sensor histories, power flows, budgets, weather timelines, or comparative metrics.
---

# Data Visualization & Telemetry

Charts exist to reveal comparisons, trends, and anomalies in under two seconds—never to decorate a card with gauges or overlapping noise. Synthesized from Edward Tufte, Stephen Few, Datawrapper, and real energy-dashboard audits.

## Data-ink & chartjunk discipline

- **Maximize data-ink (Tufte / Few):** strip heavy card-inside-card boxes, 3D bevels, vertical gridlines, and redundant axis frames. Keep only whisper-thin horizontal reference lines (`1px`, low opacity) and a clear zero-baseline (`border`/`stroke` slightly stronger at `0`).
- **No dashed moiré overlays:** never layer high-frequency dashed lines on top of dense stacked bars or filled areas (an anti-pattern observed in Home Assistant's `Power sources` chart). Encode uncertainty or typical historical ranges as a single low-alpha tinted band (`rgba(..., 0.14)`).
- **Restrained semantic color:** keep axes, historical sparklines, and background bands neutral gray/taupe; reserve saturated color exclusively for active series, positive generation/surplus, or over-budget exceptions.

## Takeaway headlines & direct labeling (Datawrapper pattern)

- **Title as the conclusion:** state what the chart shows (`Solar generation outpaced grid draw from 8:30 AM onward`) rather than a generic noun (`Power Chart`).
- **Inline color-coded spans eliminate legends:** when plotting `<= 3` series, underline or color the matching phrases directly inside the headline (`Solar generation` / `grid draw`) instead of burning vertical space on a separate legend box.
- **Direct pointer annotations:** attach peak/inflection callouts directly to the data point with a thin `1px` vertical stem and short `2-line` label (`Peak 4.1 kW` / `Noon · Clear sky`). Inspect renders to guarantee annotation labels sit in open sky and never touch neighboring curves.

## Compact encodings over heavy widgets

- **Stephen Few's linear bullet graphs over radial gauges:** replace space-wasting arc/speedometer dials with a horizontal `16–20px` bullet bar containing: (1) muted qualitative range band, (2) crisp featured measure bar, and (3) a perpendicular target marker slash (`2px`). Bullet graphs communicate actual, target, and status in one table row.
- **Tufte inline sparklines:** embed word-sized `60–80px × 20px` axis-free sparklines beside tabular numbers, terminating with a single colored endpoint dot, so `68°` or `6.8 kWh` carries 24-hour trajectory without a separate chart card.

## Directional energy & resource flow diagrams

- **Clear node-and-wire topology:** arrange sources (`Solar`, `Grid`), storage (`Battery`), and sink (`Home`) with clean orthogonal rounded elbows and small directional flow beads (`3–4px` dots).
- **Multi-arc sink rings:** encode proportional source mix (e.g. `78% solar` + `22% grid`) directly on the `Home` sink ring stroke.
- **Mandatory internal node clearance:** size node circles (`r >= 40–44px` on `340px` viewBox) and place the category label (`GRID`, `BATTERY`) *outside* the ring so two-line readouts (`↓ 3.1 kWh` / `↑ 5.5 exp`) never touch or clip the circle stroke on `390px` phones.

## Honest scales & dock clearance

- **Zero baselines on bar and area charts:** never truncate bar baselines to exaggerate minor shifts.
- **Never occlude data with floating chrome:** place time-range switchers (`Today · Nov 25`, `Week`) in the header bar or reserve explicit non-overlapping margin above/below charts so floating pills never slice across x-axis timestamps or summary table rows.
