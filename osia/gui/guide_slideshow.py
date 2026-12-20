"""A short illustrated introduction to the desktop Settings."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QFont, QGuiApplication, QKeySequence, QPainter, QPen, QRadialGradient, QShortcut,
)
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from osia import i18n
from osia.desktop_guide import SLIDES as _SLIDES
from osia.gui.navigation_icons import paint_nav_icon
from osia.gui.theme import get_theme_manager
from osia.onboarding import mark_onboarding_handled


class _SettingsIllustration(QWidget):
    """Draw the control to look for without loading any real account or settings data."""

    def __init__(self):
        super().__init__()
        self.setObjectName("guideIllustration")
        self._step = 0

    def set_step(self, step: int) -> None:
        self._step = step
        self.update()

    def paintEvent(self, event) -> None:
        palette = get_theme_manager().palette
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            painter.translate(self.width() / 2, self.height() / 2)
            scale = min(self.width() / 440, self.height() / 188, 1.5)
            painter.scale(scale, scale)
            glow = QRadialGradient(QPointF(), 100)
            glow.setColorAt(0, palette.color("primary", 68))
            glow.setColorAt(1, palette.color("primary", 0))
            painter.save()
            painter.scale(2.35, 1)
            painter.fillRect(QRectF(-100, -100, 200, 200), QBrush(glow))
            painter.restore()
            painter.translate(-210, -90)
            self._draw_example(painter, palette)
        finally:
            painter.end()

    def _draw_example(self, painter, palette) -> None:
        step = self._step
        color = palette.color
        accent = color("primary")
        ink = color("text")
        quiet = color("muted_text")

        def panel(x, y, w, h, fill, *, radius=11, border=None):
            painter.setPen(Qt.PenStyle.NoPen if border is None else QPen(border, 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(x, y, w, h), radius, radius)

        def label(x, y, w, h, text, *, size=15, tint=ink, bold=False, left=False):
            font = QFont(self.font())
            font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
            font.setPixelSize(size)
            painter.setFont(font)
            while size > 8 and painter.fontMetrics().horizontalAdvance(text) > w - 4:
                size -= 1
                font.setPixelSize(size)
                painter.setFont(font)
            painter.setPen(tint)
            align = Qt.AlignmentFlag.AlignVCenter | (
                Qt.AlignmentFlag.AlignLeft if left else Qt.AlignmentFlag.AlignHCenter
            )
            painter.drawText(QRectF(x, y, w, h), align, text)

        def control(x, y, w, text, *, selected=False):
            panel(x, y, w, 42, color("primary", 33 if selected else 12),
                  border=color("primary", 160) if selected else None)
            label(x + 6, y, w - 12, 42, text, tint=accent if selected else ink, bold=selected)

        def keys(letter):
            for x, w, key in ((100, 65, "Ctrl"), (181, 56, "Alt"), (253, 54, letter)):
                control(x, 100, w, key, selected=key == letter)

        def navigation(active):
            for index, name in enumerate(("conv", "models", "settings", "osia")):
                x = 117 + index * 62
                if name == active:
                    panel(x - 24, 91, 48, 50, color("primary", 38))
                    panel(x - 9, 134, 18, 2.5, accent, radius=1.25)
                paint_nav_icon(painter, name, x, 114, 23, accent if name == active else quiet)

        panel(24, 12, 372, 156, color("elevated_surface"), radius=23,
              border=color("primary", 40))
        if step == 0:
            panel(143, 34, 134, 37, color("background"), radius=19)
            label(143, 34, 134, 37, "Local First", size=16, tint=accent, bold=True)
            navigation("models")
            return
        if step == 6:
            panel(65, 34, 290, 42, color("primary", 12), radius=20)
            label(82, 34, 26, 42, "/", size=20, tint=accent, bold=True)
            label(110, 34, 34, 42, "@", size=18, tint=accent, bold=True)
            label(144, 34, 180, 42, i18n.t("nav.conversations"), size=13, tint=quiet, left=True)
            navigation("models")
            return

        models = i18n.t("nav.models")
        settings = i18n.t("nav.settings")
        route, heading = {
            1: ("PC", "Ollama   /   LM Studio"),
            2: (models, i18n.t("settings.choose_provider")),
            3: (models, "Ollama"),
            4: (models, "LM Studio"),
            5: (models, i18n.t("settings.choose_provider")),
            7: ("PC", i18n.t("guide.local_ai")),
            8: (i18n.t("settings.cat.models"), "ChatGPT"),
            9: (i18n.t("settings.cat.models"), "Claude API"),
            10: (settings, i18n.t("settings.cat.mcp")),
            11: (i18n.t("settings.cat.voice"), "Kokoro"),
            12: (settings, i18n.t("settings.cat.general")),
            13: (settings, i18n.t("settings.cat.mobile")),
        }[step]
        paint_nav_icon(painter, "models" if step in (1, 2, 3, 4, 5, 7) else "settings", 63, 44, 16, accent)
        label(81, 31, 284, 26, route, size=13, tint=accent, bold=True, left=True)
        label(54, 59, 249 if step == 12 else 312, 31, heading, size=19, bold=True, left=True)

        if step == 1:
            panel(54, 100, 312, 42, color("primary", 12))
            label(68, 100, 40, 42, "↓", size=22, tint=accent)
            label(112, 100, 230, 42, "Qwen3", left=True)
        elif step == 2:
            control(54, 100, 151, "Ollama", selected=True)
            control(215, 100, 151, "LM Studio")
        elif step == 3:
            label(54, 100, 136, 42, "Qwen3", left=True)
            paint_nav_icon(painter, "settings", 204, 121, 21, accent)
            control(240, 100, 126, i18n.t("models.use"), selected=True)
        elif step == 4:
            control(54, 100, 312, i18n.t("models.local_refresh"), selected=True)
        elif step == 5:
            control(54, 100, 151, "Ollama")
            control(215, 100, 151, "OpenAI")
        elif step == 7:
            panel(54, 100, 312, 42, color("primary", 12))
            label(54, 100, 312, 42, "OSIA  ↔  Ollama", tint=accent, bold=True)
        elif step == 8:
            control(54, 100, 312, i18n.t("chatgpt_account.connect"), selected=True)
        elif step == 9:
            control(54, 100, 172, "••••  ••••  ••••")
            control(236, 100, 130, i18n.t("provider.save"), selected=True)
        elif step == 10:
            control(54, 100, 151, "Gmail", selected=True)
            control(215, 100, 151, "MCP")
        elif step == 11:
            keys("P")
        elif step == 12:
            panel(310, 63, 52, 26, accent, radius=13)
            panel(339, 66, 20, 20, color("background"), radius=10)
            keys("O")
        elif step == 13:
            control(54, 100, 102, "QR", selected=True)
            control(166, 100, 200, i18n.t("updates.title"))


class GuideSlideshowDialog(QDialog):
    """Show one illustration and a short explanation per step."""

    handled = Signal(str)
    SLIDE_COUNT = len(_SLIDES["en"])

    def __init__(
        self, parent: QWidget | None = None, *,
        automatic: bool = False, state_path: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self._automatic = automatic
        self._state_path = state_path
        self._handled = False
        self._index = 0
        self._theme = get_theme_manager()
        self.setObjectName("onboardingDialog")
        self.setMinimumSize(440, 330)
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        self.resize(
            min(720, area.width() - 32) if area is not None else 720,
            min(480, area.height() - 44) if area is not None else 480,
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 24, 28, 26)
        outer.setSpacing(16)
        self._illustration = _SettingsIllustration()
        outer.addWidget(self._illustration, 1)

        footer = QHBoxLayout()
        self._footer = footer
        footer.setSpacing(20)
        copy = QVBoxLayout()
        copy.setSpacing(5)
        self._step_label = QLabel()
        self._step_label.setObjectName("guideStep")
        copy.addWidget(self._step_label)
        self._title = QLabel()
        self._title.setObjectName("guideTitle")
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setWordWrap(True)
        copy.addWidget(self._title)
        self._caption = QLabel()
        self._caption.setObjectName("guideCaption")
        self._caption.setTextFormat(Qt.TextFormat.PlainText)
        self._caption.setWordWrap(True)
        copy.addWidget(self._caption)
        footer.addLayout(copy, 1)
        self._next = QPushButton("→")
        self._next.setObjectName("guideNext")
        self._next.setFlat(True)
        self._next.setFixedSize(58, 56)
        self._next.setCursor(Qt.CursorShape.PointingHandCursor)
        self._next.setShortcut(QKeySequence(Qt.Key.Key_Right))
        self._next.clicked.connect(self._advance)
        self._previous = QShortcut(QKeySequence(Qt.Key.Key_Left), self)
        self._previous.activated.connect(self._retreat)
        footer.addWidget(self._next, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(footer)

        self._theme.theme_changed.connect(self._apply_style)
        i18n.add_listener(self._render)
        self.destroyed.connect(lambda: i18n.remove_listener(self._render))
        self._apply_style()
        self._render()

    def _render(self) -> None:
        title, caption = _SLIDES.get(i18n.get_language(), _SLIDES["en"])[self._index]
        self.setWindowTitle(i18n.t("guide.window_title"))
        self._step_label.setText(f"{self._index + 1:02d} / {self.SLIDE_COUNT:02d}")
        self._title.setText(title)
        self._caption.setText(caption)
        self._fit_copy()
        self._illustration.set_step(self._index)
        self._illustration.setAccessibleName(title)
        self._illustration.setAccessibleDescription(caption)
        self._previous.setEnabled(self._index > 0)
        label = i18n.t("guide.finish" if self._index == self.SLIDE_COUNT - 1 else "guide.next")
        self._next.setAccessibleName(label)
        shortcuts = f"{label} (→)"
        if self._index:
            shortcuts += f" · {i18n.t('guide.previous')} (←)"
        self._next.setAccessibleDescription(shortcuts)
        self._next.setToolTip(shortcuts)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_next"):
            self._fit_copy()

    def _fit_copy(self) -> None:
        """Reserve the measured text height before scaling the illustration."""
        compact = self.width() < 540 or self.height() < 390
        layout = self.layout()
        margins = (20, 12, 16, 14) if compact else (32, 24, 28, 26)
        layout.setContentsMargins(*margins)
        layout.setSpacing(8 if compact else 16)
        self._footer.setSpacing(12 if compact else 20)
        width = self.width() - margins[0] - margins[2] - self._footer.spacing() - self._next.width()
        for label in (self._title, self._caption):
            label.setMinimumHeight(max(0, label.heightForWidth(width)))

    def _retreat(self) -> None:
        if self._index > 0:
            self._index -= 1
            self._render()

    def _advance(self) -> None:
        if self._index + 1 < self.SLIDE_COUNT:
            self._index += 1
            self._render()
        else:
            self.accept()

    def done(self, result: int) -> None:
        if not self._handled:
            self._handled = True
            outcome = "completed" if result == QDialog.DialogCode.Accepted else "closed"
            if self._automatic:
                try:
                    mark_onboarding_handled(outcome, self._state_path)
                except OSError:
                    pass
            self.handled.emit(outcome)
        super().done(result)

    def _apply_style(self, _key: str = "") -> None:
        palette = self._theme.palette
        self.setStyleSheet(f"""
            QDialog#onboardingDialog {{
                background: {palette.background};
                font-family: "Segoe UI", "Helvetica Neue", "Noto Sans", sans-serif;
            }}
            QLabel#guideStep {{
                color: {palette.primary};
                font-size: 11px;
                font-weight: 600;
            }}
            QLabel#guideTitle {{
                color: {palette.text};
                font-size: 22px;
                font-weight: 600;
            }}
            QLabel#guideCaption {{
                color: {palette.muted_text};
                font-size: 14px;
            }}
            QPushButton#guideNext {{
                color: {palette.primary};
                background: transparent;
                border: none;
                padding: 0;
                font-family: "Segoe UI", "Helvetica Neue", "Noto Sans", sans-serif;
                font-size: 39px;
            }}
            QPushButton#guideNext:hover, QPushButton#guideNext:focus {{
                color: {palette.text};
            }}
        """)
        self._illustration.update()


__all__ = ["GuideSlideshowDialog"]
