---
name: design-spatial-callouts
description: Choose and lay out spatial interfaces—isometric floorplans with non-crossing perimeter leader lines, mixed bento room grids, or schematic flow topologies. Use whenever designing house maps, room overlays, ambient light pools, zone controls, or zoom-level disclosure.
---

# Spatial Interfaces, Callouts & Leader Lines

Spatial UI succeeds when geometry clarifies ownership without colliding with controls. Before drawing a floorplan, verify that a floorplan is the right spatial model—and when it is, keep controls outside the walls.

## Choose the right spatial model

1. **Architectural / isometric floorplan:** best when physical room adjacency, orientation, or fixture location (`Hall` vs `Kitchen` vs `Desk Lamp`) aids memory. Keep data inside and pull interactive pills to perimeter lanes.
2. **Mixed Bento zone/room grid (Apple Home / Mushroom pattern):** best when rapid 1-tap control across `8–20` devices beats room geometry. Group by room headers with inline telemetry (`22.8° · 57%`), vary tile proportions (`1×2` lock anchor, `1×1` light pills, `2×1` climate hero), and anchor domain filter pills (`Lights · 3 On`, `Climate · 68–72°`) at the top.
3. **Schematic topology / flow diagram (Energy / Network):** best when directional movement (`Solar → Home / Battery`, `Grid import/export`) matters more than architectural walls. See `design-data-visualization`.

## Floorplan rule: keep data inside, pull controls outside

A floorplan breaks when opaque `30–44px` buttons sit directly over furniture, walls, or neighboring fixtures.

1. **Inside the walls — ambient state and compact telemetry only:**
   - **Lit fixtures:** express light inside the room through the scene itself (warm radial glow on floor/walls) plus a small `6–8px` fixture anchor dot at the exact coordinate.
   - **Climate capsules:** place compact read-only room capsules (`ROOM` small-caps + tabular `70° 50%`) inside rooms only when the room polygon comfortably encloses them without touching walls or sibling labels.
   - **Presence:** mark a person or tag with a small floor beacon, fanning identity pills outward when two tags share a room.
2. **Outside the silhouette — interactive callout pills + leader lines:**
   - Move tappable device pills (`Desk Lamp`, `Kitchen`, `Hall`) into open margin lanes *outside* the building perimeter.
   - Connect each pill back to its fixture anchor dot with a thin (`1px–1.5px`), low-contrast dashed SVG leader line (`stroke-dasharray: 3 3` or `4 4`) and a subtle elbow bend. Never use heavy arrowheads; terminate with a clean `3–4px` endpoint dot.

## Non-crossing routing invariant

A leader line must never cross another leader line or pass behind a sibling callout pill.

- **Sector assignment:** partition fixtures by nearest outward normal into perimeter lanes (top-left, top-right, bottom-left, bottom-right, or above/below on narrow `390px` portrait screens).
- **Monotonic perimeter sorting:** sort anchors along each lane's projection axis (`x` for top/bottom lanes, `y` for side lanes) and assign pill centers in the exact same monotonic order.
- **Clearance budget:** keep `>= 14px` between any pill box and the building silhouette, `>= 6px` gap between sibling pills, and keep every pill strictly clear of top HUD chrome and bottom floating docks.

## Decoupled hit-box vs. visual ink

- Keep the visible callout pill compact (`24–28px` tall, `padding: 0 9px`) so perimeter lanes stay airy.
- Wrap every interactive pill in an invisible centered `44×44px` minimum hit target (`TOUCH_MIN`).

## Viewport framing & zoom disclosure

- **No dead voids:** never strand a landscape floorplan in the upper 35% of a `390×844` phone screen over 45% empty backdrop. Frame the house so upper and lower margins become purposeful perimeter callout lanes above a compact bottom zone dock.
- **Semantic zoom disclosure:**
  - *Whole-house rest view:* show quiet ambient light, primary perimeter light pills or room temperature capsules, and scene chips.
  - *Room-focus view:* zoom the selected room to fill ~75–80% of the clear stage above the room sheet, hide unrelated room overlays, and fan that room's device controls cleanly.

## Anti-patterns to reject

- Clustering `44px` opaque circular buttons directly on top of couches, counters, or doorways inside a selected room.
- Floating a dock or hint pill where it collides with perimeter callouts, chart axes, or summary rows.
- Placing a heavy opaque header card over the scene that steals vertical height and crushes the floorplan into a cramped band.
