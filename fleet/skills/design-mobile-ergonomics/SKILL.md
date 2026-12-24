---
name: design-mobile-ergonomics
description: Design phone-first thumb-zone layouts, WCAG 2.2 and 44px touch targets, focus appearance, pan/zoom/sheet gesture isolation, and Dynamic Type or large-text resilience. Use when building or reviewing mobile controls, sheets, lists, or responsive grids.
---

# Mobile Ergonomics & Touch Craft

Design for one-handed phone use (`390×844` baseline, plus large text / Dynamic Type accessibility sizes) and for standing use at a counter. Every layout must hold up under real fingers and real thumbs.

## Thumb-zone placement & dock clearance

- **Bottom arc (easy thumb reach):** persistent Ask bar, 5-tab bar, floating zone switchers, primary cook/next-step buttons (`>= 56px` in kitchen mode), and dismissible room sheets dock from the bottom upward.
- **Top edge (glance & infrequent switches):** greeting, date, compact mode switch, and `Reset view` / `Settings` actions. Never force users to reach top corners for repetitive room or light toggling.
- **Zero dock occlusion (Home Assistant Energy lesson):** never float a fixed bottom pill or date dock over scrollable tables, chart x-axes, or summary rows. Place range switchers inline in the header or enforce explicit bottom padding (`>= dockHeight + 24px`) above safe areas (`--safe-bottom`).

## Touch targets, spacing & focus appearance

- **Ergonomic minimum vs. compliance floor:** meet **Apple HIG (`44×44pt`) / Material (`48×48dp`)** for every interactive button, chip, close target, and spatial pin—never settling for the bare **WCAG 2.2 SC 2.5.8 (`24×24px`)** legal floor on mobile touch controls. Keep compact visual pills (`26–30px` tall) wrapped in an invisible `44×44px` centered hit box.
- **Separation:** keep `>= 8px` clear gap between adjacent touch targets in sheets, grids, and toolbars (`>= 6px` in tight perimeter callout lanes) to prevent thumb mis-taps.
- **Horizontal rail overflow safety:** on `390px` tab or chip rails, never let a scroll chevron overlap clipped tab text (`Wat >` defect). Wrap pills cleanly, use edge gradient fades with clear icon padding, or switch to a 3–4 item segmented control.
- **WCAG 2.2 SC 2.4.13 Focus Appearance:** custom keyboard/switch focus indicators must form at least a `2px` perimeter around the control with `>= 3:1` contrast against adjacent surfaces (`outline-offset: 2px`).

## Gesture & scroll isolation

- **Sibling sheets over zoom canvases:** a bottom sheet (`Sheet`, `RoomPanel`) must sit as a sibling outside pan/zoom containers with `overscroll-behavior: contain` and `touch-action: pan-y` so scrolling inside the sheet never pans the map behind it.
- **Scroll-to-drag intent lockout (Vaul drawer pattern):** inside scrollable sheets, lock drag-to-dismiss until `scrollTop <= 0`, with a `~100ms` guard after momentum scroll hits the top so a fast flick up never accidentally slams the drawer shut.
- **Drag vs. tap disambiguation:** pan/zoom canvases require pointer travel past tap slop (`~8px`) before capturing, and swallow trailing clicks on release.
- **Explicit handle dismissal:** drag-to-dismiss sheets need a visible grab target (`minHeight: 44`), backdrop tap, `Escape`, and an explicit close button (`>= 44×44px` hit box).
- **Typing sheets are keyboard-first.** The hub's web view ignores the keyboard safe area, so a bottom-fixed sheet is covered by the keyboard: about 380 pt at 390×844, which is 336 pt of keyboard plus the 44 pt web form bar.
  - A form you type into gets a full-height sheet with its actions in the header, as Calendar.app's New Event does. Do not put a Save at the bottom.
  - Always render a keyboard-up frame, and label it as a model.
  - Hub Plan #251, 2026-12-01: the sheet was never short, only covered.
- **16 px input floor.** iOS zooms any focused input under 16 px, and in a web view that zoom can stay. Every `input`, `select` and `textarea` needs a computed `font-size >= 16px`, checked in the audit. Page zoom in the app is turned off by the `/home` viewport, and text size rides Dynamic Type through `--text-scale` instead.

## Large text & Dynamic Type resilience

- **Responsive grid collapse:** multi-column control grids use `repeat(auto-fit, minmax(min(100%, 9.5em), 1fr))` so they stay 2-up at `1.0×` and collapse cleanly to 1 column at `--text-scale >= 1.35`.
- **SwiftUI accessibility sizes:** switch horizontal control rows to `AnyLayout(VStackLayout)` when `dynamicTypeSize.isAccessibilitySize` is true, and give stacked buttons full width.
- **No horizontal clipping or mid-word breaks:** never put `white-space: nowrap` on multi-word inline pills inside prose (`2 quartered fennel bulbs` clipping defect); reserve `nowrap` for short status badges and use `minWidth: 0` + `overflow-wrap: anywhere` on flexible labels.
