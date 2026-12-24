"""Shared style constants and helpers for data-viz skills.

Imported by sparkline-render, discord-chart, and small-multiples-render.
No external deps beyond matplotlib (guarded — only imported when needed).
"""

# ── Sparkline ────────────────────────────────────────────────────────────────

# UTF-8 block characters U+2581 – U+2588 (eight levels).
SPARK_CHARS = "▁▂▃▄▅▆▇█"

# Middle block used for single-value series.
SPARK_MID = "▄"

# ── Discord mobile sizing ─────────────────────────────────────────────────────

MOBILE_WIDTH_PX = 600
MOBILE_HEIGHT_PX = 360
MOBILE_DPI = 144

# ── Colour palette ────────────────────────────────────────────────────────────

# Dark background matching Discord dark-mode body.
BG_COLOR = "#36393f"
# Default foreground / data colour.
FG_COLOR = "#dcddde"
# Accent: gold that matches autonomous-mode embeds.
ACCENT_COLOR = "#f1c40f"

# ── Font sizes ────────────────────────────────────────────────────────────────

TICK_FONTSIZE = 12
TITLE_FONTSIZE = 14


# ── Matplotlib helpers ────────────────────────────────────────────────────────

def apply_discord_style(fig, ax):
    """Apply Discord dark-theme styling to a matplotlib figure/axes pair."""
    fig.patch.set_facecolor(BG_COLOR)
    ax.set_facecolor(BG_COLOR)
    for spine in ax.spines.values():
        spine.set_color(FG_COLOR)
    ax.tick_params(colors=FG_COLOR, labelsize=TICK_FONTSIZE)
    ax.xaxis.label.set_color(FG_COLOR)
    ax.yaxis.label.set_color(FG_COLOR)
    ax.title.set_color(FG_COLOR)


def apply_range_frame(ax, xs, ys):
    """Shrink axes spines to data range (Tufte range-frame).

    Sets x-spine to [min(xs), max(xs)] and y-spine to [min(ys), max(ys)].
    Only bottom and left spines are kept; top and right are hidden.
    """
    import matplotlib as _mpl  # noqa: F401 — ensure import

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    if xs:
        xmin, xmax = min(xs), max(xs)
        ax.spines["bottom"].set_bounds(xmin, xmax)
    if ys:
        ymin, ymax = min(ys), max(ys)
        ax.spines["left"].set_bounds(ymin, ymax)
