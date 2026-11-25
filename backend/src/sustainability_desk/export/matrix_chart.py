# ABOUTME(en): Renders the scored materiality matrix for the report preview and Word.
# ABOUTME(en): Thresholds and scores determine placement. Measured labels keep every plotted topic readable.
from __future__ import annotations

import json
from collections import defaultdict
from io import BytesIO
from math import ceil, floor
from typing import AbstractSet

from matplotlib import patheffects
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.transforms import Bbox

from sustainability_desk.contract.assessment_classify import DEFAULT_THRESHOLD
from sustainability_desk.contract.knowledge_packages import BACKEND, KnowledgePackage
from sustainability_desk.contract.loader import assessment_vocabulary, load_package_contract
from sustainability_desk.contract.models import AssessmentResult, Materiality, MaterialityThreshold
from sustainability_desk.contract.topic_registry import load_topic_contract
from sustainability_desk.export.chart_fonts import configure_chart_font

MATRIX_IMAGE_BLOCK_ID = "sm.matrix_image"

_MATRIX_COLORS = json.loads((BACKEND / "data" / "materiality_matrix_colors.json").read_text(encoding="utf-8"))
_INK = "#3C443E"
_AXIS = "#677069"
_GRID = "#E2E6E1"
_LEADER = "#A5AEA6"
_VISIBLE_CATEGORIES: frozenset[str] = frozenset(_MATRIX_COLORS["quadrants"])

_CHOSEN_FONT = configure_chart_font()


def parse_visible_materialities(visible: str) -> set[Materiality]:
    """解析交互预览的过滤参数（逗号分隔分类名）；忽略空片段，未知分类报错。"""
    parsed: set[Materiality] = set()
    for token in visible.split(","):
        token = token.strip()
        if not token:
            continue
        if token not in _VISIBLE_CATEGORIES:
            raise ValueError(f"未知的矩阵过滤分类：{token}")
        parsed.add(token)  # type: ignore[arg-type] — 已由 _VISIBLE_CATEGORIES 校验
    return parsed


def _score_ticks(threshold: float, radius: float, maximum: float, pixels: float) -> list[float]:
    step = 0.5 if radius <= 1.4 else 1.0
    lower = max(0, ceil((threshold - radius) / step))
    upper = floor(min(maximum, threshold + radius) / step)
    majors = [index * step for index in range(lower, upper + 1) if abs(index * step - threshold) * pixels / (2 * radius) >= 24]
    return sorted([*majors, threshold])


def render_materiality_matrix(
    assessment: AssessmentResult,
    *,
    package: KnowledgePackage,
    threshold: MaterialityThreshold | None = None,
    visible_materialities: AbstractSet[Materiality] | None = None,
) -> bytes:
    """Draw the same four equal-area quadrants for full and filtered views.

    The scale is derived from all scored topics. A filter changes only the plotted topics,
    and the default Word path renders every scored topic.
    """
    scored = [topic for topic in assessment.topics if topic.determination == "scored"]
    if not scored:
        raise ValueError("评估无议题，无法渲染双重重要性矩阵图")
    shown = [topic for topic in scored if visible_materialities is None or topic.materiality in visible_materialities]
    th = threshold or assessment.threshold or DEFAULT_THRESHOLD
    tf, ti = float(th.financial), float(th.impact)
    radius = max(
        0.5,
        *(abs(topic.financialScore - tf) for topic in scored),
        *(abs(topic.impactScore - ti) for topic in scored),
    ) * 1.18
    lo_f, hi_f, lo_i, hi_i = tf - radius, tf + radius, ti - radius, ti + radius

    figure = Figure(figsize=(6.4, 4.0), dpi=145, facecolor="white")
    canvas = FigureCanvasAgg(figure)
    ax = figure.subplots()
    figure.subplots_adjust(left=0.085, right=0.968, bottom=0.17, top=0.90)
    ax.set(xlim=(lo_f, hi_f), ylim=(lo_i, hi_i))
    for kind, x, y in (("impact", lo_f, ti), ("dual", tf, ti), ("non", lo_f, lo_i), ("financial", tf, lo_i)):
        ax.add_patch(Rectangle((x, y), radius, radius, facecolor=_MATRIX_COLORS["quadrants"][kind], linewidth=0, zorder=0))

    scale = load_package_contract(package).assessmentScoreScale
    maximum = float(scale.maximum) if scale is not None else max(
        tf, ti, *(max(topic.financialScore, topic.impactScore) for topic in scored),
    )
    ax.set_xticks(_score_ticks(tf, radius, maximum, ax.bbox.width))
    ax.set_yticks(_score_ticks(ti, radius, maximum, ax.bbox.height))
    ax.tick_params(colors=_AXIS, labelsize=9, length=0, pad=6)
    for axis, line in ((ax.xaxis, tf), (ax.yaxis, ti)):
        ticks = axis.get_majorticklocs()
        axis.set_ticklabels([f"{value:g}" for value in ticks])
        for label, value in zip(axis.get_ticklabels(), ticks):
            if value == line:
                label.set_color(_INK)
                label.set_fontweight("bold")

    ax.set_axisbelow(True)
    ax.grid(color=_GRID, linewidth=0.65)
    ax.axvline(tf, color=_AXIS, linewidth=0.8, linestyle=(0, (4, 4)), zorder=2)
    ax.axhline(ti, color=_AXIS, linewidth=0.8, linestyle=(0, (4, 4)), zorder=2)
    for side, spine in ax.spines.items():
        spine.set_visible(side in {"bottom", "left"})
        spine.set_color("#C7CCC6")
        spine.set_linewidth(0.8)
    axes = assessment_vocabulary(package).materialityAxes
    ax.text(0, 1.05, axes.impact, transform=ax.transAxes, color=_INK, fontsize=10.5)
    ax.text(1, -0.15, axes.financial, transform=ax.transAxes, color=_INK, fontsize=10.5, ha="right")

    registry = load_topic_contract(package).assessmentTopicsById
    names_at: dict[tuple[float, float], list[str]] = defaultdict(list)
    for topic in shown:
        names_at[float(topic.financialScore), float(topic.impactScore)].append(registry[topic.assessmentTopicId].name)
    ax.scatter(
        [topic.financialScore for topic in shown], [topic.impactScore for topic in shown],
        s=38, color=[_MATRIX_COLORS["priorityPoint" if topic.materiality == "dual" else "point"] for topic in shown],
        edgecolors="white", linewidths=1.15, zorder=4,
    )
    overflow = _label_points(canvas, ax, names_at)

    png = BytesIO()
    figure.savefig(png, format="png", dpi=230, bbox_inches="tight" if overflow else None)
    return png.getvalue()


def _label_points(canvas: FigureCanvasAgg, ax: Axes, names: dict[tuple[float, float], list[str]]) -> bool:
    """Measure each label, place it near its actual point and use an exterior margin when crowded."""
    if not names:
        return False
    canvas.draw()
    renderer = canvas.get_renderer()
    bounds = ax.bbox.padded(-5)
    coordinates = {point: ax.transData.transform(point) for point in names}
    occupied = [Bbox.from_bounds(x - 7, y - 7, 14, 14) for x, y in coordinates.values()]
    inverse = ax.transData.inverted()
    margin_top = bounds.y1
    for point in sorted(names, key=lambda position: (-position[1], position[0])):
        x, y = coordinates[point]
        label = ax.text(*point, "\n".join(names[point]), color=_INK, fontsize=9.6, va="bottom",
                        linespacing=1.2, zorder=5, path_effects=[patheffects.withStroke(linewidth=2, foreground="white")])
        extent = label.get_window_extent(renderer=renderer)
        width, height = extent.width, extent.height
        box = _nearby_label(x, y, width, height, bounds, occupied)
        if box is None:
            box = Bbox.from_bounds(bounds.x1 + 21, margin_top - height, width, height)
            margin_top = box.y0 - 7
        occupied.append(box.padded(2))
        label.set_position(inverse.transform((box.x0, box.y0)))
        anchor_x, anchor_y = inverse.transform((min(max(x, box.x0), box.x1), min(max(y, box.y0), box.y1)))
        ax.plot([point[0], anchor_x], [point[1], anchor_y], color=_LEADER, linewidth=0.5, clip_on=False, zorder=3)
    return margin_top != bounds.y1


def _nearby_label(
    x: float, y: float, width: float, height: float, bounds: Bbox, occupied: list[Bbox],
) -> Bbox | None:
    if width > bounds.width or height > bounds.height:
        return None
    for gap in (11, 22, 38, 58, 86, 119):
        for left, top in (
            (x + gap, y - height / 2), (x - gap - width, y - height / 2),
            (x - width / 2, y + gap), (x - width / 2, y - gap - height),
            (x + gap, y + gap), (x - gap - width, y - gap - height),
            (x - gap - width, y + gap), (x + gap, y - gap - height),
        ):
            box = Bbox.from_bounds(min(max(left, bounds.x0), bounds.x1 - width),
                                   min(max(top, bounds.y0), bounds.y1 - height), width, height)
            if not any(box.overlaps(other) for other in occupied):
                return box
    return None
