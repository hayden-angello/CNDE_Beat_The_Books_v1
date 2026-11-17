"""One look for every chart in the repo.

The colours are a validated colour-blind-safe set (three series at most per chart), text is
always ink and never a series colour, and gridlines stay out of the data's way.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Rectangle  # noqa: E402

SURFACE = "#fcfcfb"
INK, INK_SECONDARY, INK_MUTED = "#0b0b0b", "#52514e", "#898781"
GRID, AXIS = "#e1e0d9", "#c3c2b7"
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"  # series 1 to 3, always in this order
SERIES = [BLUE, ORANGE, AQUA]
NEUTRAL = "#c3c2b7"  # context marks: everything that is not the point of the chart


def new_figure(width: float = 8.0, height: float = 4.2, ncols: int = 1, sharey: bool = False):
    fig, axes = plt.subplots(1, ncols, figsize=(width, height), sharey=sharey)
    fig.patch.set_facecolor(SURFACE)
    for ax in ([axes] if ncols == 1 else axes):
        style_axes(ax)
    return fig, axes


def style_axes(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.spines["bottom"].set_linewidth(1)
    ax.tick_params(colors=INK_MUTED, labelsize=9, length=0)
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.set_axisbelow(True)
    ax.xaxis.label.set_color(INK_SECONDARY)
    ax.yaxis.label.set_color(INK_SECONDARY)


def title(ax, text: str, subtitle: str | None = None) -> None:
    """A bold claim above the plot and, under it, one line saying what is plotted."""
    ax.annotate(text, (0, 1), xytext=(0, 24 if subtitle else 10), xycoords="axes fraction",
                textcoords="offset points", color=INK, fontsize=11.5, fontweight="bold", va="bottom")
    if subtitle:
        ax.annotate(subtitle, (0, 1), xytext=(0, 8), xycoords="axes fraction", textcoords="offset points",
                    color=INK_SECONDARY, fontsize=9, va="bottom")


def ranked_bars(ax, labels: list[str], values: list[float], heading: str, subtitle: str | None = None,
                fmt: str = "{:.0%}", color: str = BLUE) -> None:
    """Horizontal bars in the order given, square at the baseline and rounded at the data end,
    each with its value at the tip. Sets the title itself because the corner radius is measured
    from the final layout."""
    fig = ax.figure
    ax.grid(False)
    ax.spines["bottom"].set_visible(False)
    top = max(values) if len(values) else 1.0
    thickness = 0.56
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels[::-1], color=INK_SECONDARY, fontsize=9)
    ax.set_xticks([])
    ax.set_xlim(0, top * 1.14)
    ax.set_ylim(-0.6, len(values) - 0.4)
    title(ax, heading, subtitle)
    fig.tight_layout(rect=(0, 0, 1, 0.9 if subtitle else 0.94))
    fig.canvas.draw()
    box = ax.get_window_extent()
    x_per_px, y_per_px = (top * 1.14) / box.width, len(values) / box.height
    radius = 4 * fig.dpi / 96 * x_per_px  # four screen pixels, whatever the figure's size
    for i, value in enumerate(values):
        y = len(values) - 1 - i
        if value > radius * 2:
            ax.add_patch(FancyBboxPatch((0, y - thickness / 2), value, thickness, linewidth=0, facecolor=color,
                                        boxstyle=f"round,pad=0,rounding_size={radius}",
                                        mutation_aspect=y_per_px / x_per_px))
            ax.add_patch(Rectangle((0, y - thickness / 2), value / 2, thickness, linewidth=0, facecolor=color))
        elif value > 0:
            ax.add_patch(Rectangle((0, y - thickness / 2), value, thickness, linewidth=0, facecolor=color))
        ax.text(value + top * 0.012, y, fmt.format(value), va="center", ha="left", color=INK_SECONDARY, fontsize=9)


def end_labels(ax, lines: list[tuple[str, float, float]], dx: float) -> None:
    """Name each line at its last point (x, y), in ink. Lines that end on the same value share one label."""
    low, high = ax.get_ylim()
    gap = (high - low) * 0.06
    merged: list[list] = []
    for name, x, y in sorted(lines, key=lambda item: item[2]):
        if merged and abs(y - merged[-1][2]) < gap:
            merged[-1][0] += " and " + name.lower()
        else:
            merged.append([name, x, y])
    for name, x, y in merged:
        ax.annotate(name, (x, y), xytext=(x + dx, y), color=INK_SECONDARY, fontsize=9, va="center")


def save(fig, path, layout: bool = True) -> None:
    if layout:
        fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)
