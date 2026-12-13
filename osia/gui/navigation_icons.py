"""The same OSIA glyphs for live navigation and the offline Settings guide."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen


def paint_gear(painter: QPainter, cx: float, cy: float, size: float, color: QColor) -> None:
    """Paint a toothed ring with a hollow center."""
    outer = size / 2
    inner = outer * 0.62
    teeth = 8
    path = QPainterPath()
    path.moveTo(cx + outer, cy)
    for index in range(1, teeth * 2):
        angle = index * math.pi / teeth
        radius = inner if index % 2 else outer
        path.lineTo(cx + radius * math.cos(angle), cy + radius * math.sin(angle))
    path.closeSubpath()
    hole = QPainterPath()
    hole.addEllipse(QPointF(cx, cy), outer * 0.40, outer * 0.40)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawPath(path.subtracted(hole))


def _paint_bubble(p, cx, cy, s, color) -> None:
    """Rounded speech bubble with a little tail at the bottom-left."""
    w = s
    h = s * 0.82
    body = QRectF(cx - w / 2, cy - h / 2 - 1, w, h)
    path = QPainterPath()
    path.addRoundedRect(body, 6, 6)
    # Tail
    tail = QPainterPath()
    tail.moveTo(cx - w * 0.18, body.bottom() - 1)
    tail.lineTo(cx - w * 0.34, body.bottom() + s * 0.22)
    tail.lineTo(cx + w * 0.02, body.bottom() - 1)
    tail.closeSubpath()
    path = path.united(tail)
    p.setPen(QPen(color, 2.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


def _paint_sparkle(p, cx, cy, s, color) -> None:
    """A four-point sparkle/star (concave diamond)."""
    r = s / 2
    waist = r * 0.32      # how far the concave mid-points pull in
    path = QPainterPath()
    path.moveTo(cx, cy - r)                 # top
    path.lineTo(cx + waist, cy - waist)
    path.lineTo(cx + r, cy)                 # right
    path.lineTo(cx + waist, cy + waist)
    path.lineTo(cx, cy + r)                 # bottom
    path.lineTo(cx - waist, cy + waist)
    path.lineTo(cx - r, cy)                 # left
    path.lineTo(cx - waist, cy - waist)
    path.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPath(path)


def _paint_person(p, cx, cy, s, color) -> None:
    """A person/identity silhouette — a head circle above a shoulders dome."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    # Head.
    head_r = s * 0.21
    head_cy = cy - s * 0.24
    p.drawEllipse(QPointF(cx, head_cy), head_r, head_r)
    # Shoulders — the top half of an ellipse sitting just below the head.
    sw = s * 0.80          # shoulder width
    sh = s * 0.64          # full ellipse height (only the top half is drawn)
    shoulders_cy = cy + s * 0.28
    rect = QRectF(cx - sw / 2, shoulders_cy - sh / 2, sw, sh)
    path = QPainterPath()
    path.moveTo(rect.left(), shoulders_cy)
    path.arcTo(rect, 180, -180)   # left → over the top → right
    path.closeSubpath()           # flat bottom
    p.drawPath(path)


def paint_nav_icon(
    painter: QPainter, kind: str, cx: float, cy: float, size: float, color: QColor,
) -> None:
    draw = {
        "conv": _paint_bubble,
        "models": _paint_sparkle,
        "settings": paint_gear,
        "osia": _paint_person,
    }.get(kind)
    if draw is not None:
        draw(painter, cx, cy, size, color)
