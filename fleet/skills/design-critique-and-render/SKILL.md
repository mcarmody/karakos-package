---
name: design-critique-and-render
description: Critique UI designs against real external benchmarks and render visual studies or prototypes with Playwright before proposing or shipping changes. Use at the start of a design review and before declaring any visual, UX, or interaction work complete.
---

# Visual Critique & Render Loop

Never design or review a screen from code or CSS values alone. Draw it, render it across the real household viewports, open every PNG with your own eyes, and critique the pixels with the same rigor applied to external benchmarks.

## The render-and-inspect loop

1. **Capture the full household matrix:**
   - **Phone portrait (primary):** `390×844` with `hasTouch: true`.
   - **Desktop / tablet:** `1280×800`.
   - **Both themes:** `[data-theme="light"]` and `[data-theme="dark"]` (plus `#000` OLED context for iOS).
   - **Large text / Dynamic Type:** `--text-scale: 1.35` to `1.5` (and `.isAccessibilitySize` on iOS).
   - **Use isolated Playwright or `ui-preview`:** never fight the shared MCP browser lock, and crop screenshots to the relevant stage or component when posting.
2. **Inspect seven visual checkpoints on every PNG:**
   - **Viewport budget & zero boilerplate:** how much of the screen does primary content own vs. stacked chrome, welcome banners, or dead backdrop void? Flag any screen where header chrome exceeds `~16%` over a spatial stage or leaves `> 25%` empty void.
   - **Collision & dock-occlusion audit:** do any floating docks, date pickers, `44×44px` hit boxes, annotations, or leader lines overlap chart axes, summary rows, sibling pills, or the Ask bar? Check horizontal tab rails at `390px` for clipped text colliding with scroll chevrons.
   - **Internal node & badge clearance:** do multi-line values inside circular nodes (`Grid`, `Battery`), gauges, or tight pills touch strokes or clip at the edge under `scale >= 1.25`?
   - **First-frame readiness & 3-second glance:** at `0.5s` (no entrance `blur()` lag!), what draws the eye first? At `1.5s`, are primary states (`On/Off`, `Solar vs Grid`, `Step 2`) obvious? At `3.0s`, are tappable controls clearly distinct from read-only telemetry, with zero dead disabled slider stubs?
   - **APCA dark-mode & contrast check:** verify dark-mode secondary labels hold `Lc >= 60` (`>= 75` for body prose) and light-mode text holds `>= 4.5:1`.
   - **State & edge-case coverage:** verify `on`, `off`, `:active` press, `pending`, `offline/unavailable` (dashed), `error`, `empty`, `focus-visible` (`2px` ring), and long/multi-word labels (`overflow-wrap: anywhere`, no clipped `nowrap` prose tags).
   - **Reduced motion:** verify zero spatial/blur motion when `prefers-reduced-motion: reduce` is active.
3. **Fix visually, then re-render:**
   - Any overlap, line crossing, clipping, dock occlusion, or wasted viewport found in the screenshot gets fixed and re-rendered before the design is considered done.

## Asset & external-reference rules

- Study real external interfaces freely via Playwright in `scratch/nerdanel/` (gitignored), and cite them by title and URL in notes. Never commit, upload, or post screenshots or crops of someone else's product or home—commit and post only original studies you drew yourself.
- For raster concept art or spatial mood experiments, use `skills/image-gen` with the `local` desktop backend only—never a paid external API without explicit principal approval.
- When delivering UI work, remember `HOUSE_STYLE.md` and `skills/ui-screenshots`: screenshots of the real render are mandatory—text descriptions never substitute for looking at the pixels.
