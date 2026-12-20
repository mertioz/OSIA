#!/usr/bin/env python3
"""
OSIA Main Popup — floating panel that opens below the Dynamic Island.

The popup is a frameless, always-on-top dark-glassmorphism panel
containing:

* a chat history view (the default page),
* a bottom text input row with file/send buttons,
* a 3-icon bottom nav (Conversations / Model / Settings).

Each nav icon swaps the central content with a dedicated panel
implemented in :mod:`osia.gui.panels`.

The popup itself is thin glue — message rendering, panel state, and the
agent live in the host application (``osia/main.py``). The popup exposes
signals/slots so the host can wire up the actual behaviour without the
GUI knowing about threads or persistence.
"""

import html
import json
import math
import re
import shlex
import sys
import threading
import webbrowser
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

import qrcode

from PySide6.QtCore import (
    Qt, QEvent, Signal, Slot, QTimer, QPropertyAnimation, QEasingCurve, QPoint,
    QRect, QRectF, QPointF, QSize, QFileSystemWatcher, QVariantAnimation,
    QParallelAnimationGroup, QUrl, QProcess, QThreadPool, QTime, QDate, QLocale,
)
from PySide6.QtGui import (
    QColor, QPainter, QPainterPath, QGuiApplication, QPen, QPixmap, QIcon,
    QTextCursor, QTextDocument, QTextOption, QImage, QBrush, QLinearGradient,
    QDesktopServices,
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QScrollArea, QStackedWidget, QListWidget, QAbstractItemView, QFrame,
    QSizePolicy, QFileDialog, QComboBox,
    QButtonGroup, QTabBar, QGridLayout, QDialog, QTextEdit, QInputDialog, QLayout, QMenu,
    QToolTip, QMessageBox, QTextBrowser, QBoxLayout, QListView, QListWidgetItem,
    QStyle, QStyleOptionButton, QStylePainter, QStyledItemDelegate, QAbstractSpinBox, QTimeEdit,
)
from shiboken6 import isValid

from osia import conversations
from osia import personality
from osia import legal
from osia.agent import strip_tool_artifacts
from osia.chat_screenshots import normalize_screenshots, screenshot_path, screenshot_preview
from osia.memory import (
    MemoryConflictError, MemorySecretError, MemoryStore, MemoryValidationError,
    default_store as default_memory_store,
)
from osia.models import (
    LOCAL_PROVIDERS, PROVIDERS, get_all_models_cached as get_all_models,
    current_model_pair, provider_for_model_cached, refresh_local_models_async,
)
from osia.config import (
    load_api_keys, load_settings, set_setting, set_api_key,
    get_api_key, load_mobile_token, regenerate_mobile_token,
    get_setting, get_mcp_token, set_mcp_token, delete_mcp_token,
    delete_mcp_oauth, get_mcp_oauth, edit_oauth_entry,
    get_oauth_client, set_oauth_client,
    get_reasoning_settings, set_model_reasoning_option, settings_transaction,
)
from osia.reasoning import get_reasoning_options, model_reasoning_settings_key
from osia.mobile_model_catalogue import (
    build_model_inventory,
    configured_api_providers,
)
from osia.utils.systemd_manager import (
    is_service_enabled, enable_service, disable_service, get_service_status,
    restart_service, stop_service,
)
from osia.utils.assets import autostart_enabled, set_autostart
from osia import i18n
from osia import timefmt, windows_store
from osia.perf import perf_timer
from osia.gui.motion import (
    MOTION, ContentTransition, MotionController, ThemeTransition,
    reduced_motion_requested,
)
from osia.gui.navigation_icons import paint_gear, paint_nav_icon
from osia.gui.switch import OsiaSwitch
from osia.gui.streaming import DesktopTextStreamController
from osia.gui.theme import PALETTES, get_theme_manager, themed_stylesheet
from osia.gui.window_corners import use_painted_window_corners
from osia.gui.network_permissions import NetworkPermissions
from osia.gui.cursors import ButtonCursorPolicy
from osia.gui.thinking_orbs import ThinkingOrbs
from osia.gui.update_ui import UpdateBanner, UpdateController, UpdateSettingsSection
from osia.desktop_attachments import (
    DesktopAttachmentError,
    DraftAttachment,
    readable_file_size,
    stage_attachment,
)
from osia.gui.slash_palette import SlashCommandPalette
from osia.slash_commands import (
    CapabilityRequirements,
    ConnectorHint,
    ConversationRef,
    EMPTY_DIRECTIVES,
    ModelOverride,
    SlashDirectiveError,
    SlashTurnDirectivesV1,
    consume_palette_prefix,
    conversation_mention,
    escaped_literal_text,
)

# ── Visual constants ────────────────────────────────────────────────────────

# WOR-48: the popup was intentionally made smaller / more minimalist here
# (520×640 → 440×560). This deliberately overrides the CLAUDE.md POPUP_W=520
# protection — do not "restore" it to 520 without a new explicit request.
POPUP_W = 440
POPUP_H = 560
# WOR-48 P3 — the window width is dynamic per page: COMPACT (POPUP_W) for
# chat/conversations/models/OSIA, WIDE for the Settings master-detail layout
# (category navigation alongside a scrollable detail panel). Height never
# changes. WOR-48 audit #2: the width now SNAPS to its target in
# MainPopup._animate_width (no tween — the old animation slid the settings nav
# under the cursor and swallowed the first category click).
POPUP_W_WIDE = 640
RADIUS = 16     # WOR-48 P3: 20 → 16, lightly-rounded rectangle (not pill-like)
COMPOSER_BUTTON_SIZE = 34
COMPOSER_BUTTON_RADIUS = 8
COMPOSER_ICON_SIZE = 14
# WOR-48 audit #2 — the non-Windows drop shadow is painted BY HAND in
# MainPopup.paintEvent
# (no QGraphicsDropShadowEffect, which makes Qt render the widget off-screen and
# thereby defeats the per-frame transparent clear, leaving ghost rectangles on
# the translucent moving/resizing window). SHADOW_MARGIN is the transparent
# canvas band reserved around the card for that shadow: the card is inset by it,
# and the window's outer layout margin = SHADOW_MARGIN + the card's own 11px
# internal padding (so content keeps exactly the breathing room it had before).
SHADOW_MARGIN = 27
SHADOW_LAYERS = 9     # concentric rounded-rect outlines faking a blurred shadow
SHADOW_STEP = 2       # px each successive ring expands outward from the card
SHADOW_DY = 8         # downward shadow offset (light reads as coming from above)
SHADOW_ALPHA = 45     # alpha of the innermost (darkest) ring; fades to 0 outward
# WOR-237: Windows must not paint the broad external halo.  The inset, window
# geometry, translucent clear and rounded glass card remain unchanged.
_PAINT_EXTERNAL_WINDOW_SHADOW = sys.platform != "win32"
STARTUP_SERVICES = ("osia-server.service",)

# Official API-key pages opened by the "Get API key" → Browse button on each
# provider's configuration card. Ollama is local and has no key page.
PROVIDER_KEY_URLS = {
    "anthropic": "https://platform.claude.com/settings/keys",
    "openai":    "https://platform.openai.com/api-keys",
    "google":    "https://aistudio.google.com/apikey",
    "deepseek":  "https://platform.deepseek.com/api_keys",
    "xai":       "https://console.x.ai",
    "groq":      "https://console.groq.com/keys",
    "mistral":   "https://console.mistral.ai/api-keys",
    "openrouter": "https://openrouter.ai/settings/keys",
}

# Per-provider accent colors used for the dot indicators on the model panel
# provider grid and the settings provider rows.
PROVIDER_COLORS = {
    "anthropic": "#d97757",   # Anthropic clay
    "openai":    "#10a37f",   # OpenAI teal
    "deepseek":  "#4d6bfe",   # DeepSeek blue
    "google":    "#4285f4",   # Google blue
    "xai":       "#cfcfcf",   # xAI light
    "groq":      "#f55036",   # Groq orange
    "mistral":   "#FA520F",   # Mistral orange
    "openrouter": "#a99cff",
    "ollama":    "#69c88c",   # Local green
    "lmstudio":  "#81b7dc",
}

# Providers with a free tier worth calling out — provider key → i18n key of
# the tooltip shown by the "!" info badge next to the provider's name in the
# model panel grid and the settings provider card.
FREETIER_INFO_KEYS = {
    "google": "google_freetier_info",
    "groq":   "groq_freetier_info",
}


# ── Helpers ─────────────────────────────────────────────────────────────────

def _format_time(ts: str | None, *, clock_12h: bool | None = None) -> str:
    if not ts:
        return ""
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
        day = QLocale(i18n.get_language()).toString(
            QDate(dt.year, dt.month, dt.day), QLocale.FormatType.ShortFormat
        )
        return f"{day} · {timefmt.format_hm(dt.hour, dt.minute, clock_12h=clock_12h)}"
    except (ValueError, TypeError, OSError, OverflowError, AttributeError):
        return ""


def _is_deleted(widget: QWidget | None) -> bool:
    """True when *widget*'s underlying C++ object has been destroyed.

    Qt can delete child widgets from the C++ side (e.g. while a layout is
    cleared); the Python wrapper then raises RuntimeError on any access.
    """
    return widget is None or not isValid(widget)


def _display_text(content) -> str:
    """Reduce a stored message content to its displayable text.

    Returns "" when the message must not be rendered at all:
    - internal tool-result feedback (a string starting with
      ``<tool_result>``, or a vision content-parts list),
    - content that is empty once every tool artifact (``<tool_call>``
      blocks, bare ``{"tool": ...}`` JSON, reasoning blocks, Llama special
      tokens) is stripped.

    An empty message rendered as a bubble shows up as a phantom thin
    violet line in the chat — callers MUST skip messages that come back
    empty here.

    Guard against over-stripping: ``strip_tool_artifacts`` returns the raw
    text (and logs a warning) when stripping would empty a message that
    doesn't actually look like tool/reasoning markup — a normal response
    must never silently vanish from the chat.
    """
    if content is None:
        return ""
    # Vision tool feedback stores content as a list of parts — internal.
    if not isinstance(content, str):
        return ""
    if content.lstrip().startswith("<tool_result>"):
        return ""
    return strip_tool_artifacts(content)


def _mask_token(token: str) -> str:
    """Mask a pairing token for display, keeping only the first/last 2 chars
    (e.g. ``02****************dk``). Short or empty tokens are masked safely.
    """
    if not token:
        return "—"
    if len(token) <= 6:
        return token[:1] + "*" * max(1, len(token) - 1)
    return token[:2] + "*" * (len(token) - 4) + token[-2:]


def _pairing_qr_pixmap(token: str, target_size: int = 252) -> QPixmap:
    """Render *token* as a high-contrast QR pixmap without writing it to disk."""
    if not token:
        return QPixmap()
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=1,
        border=4,
    )
    qr.add_data(token, optimize=0)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    module_size = max(1, target_size // len(matrix))
    image_size = len(matrix) * module_size
    image = QImage(image_size, image_size, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("black"))
    for row, modules in enumerate(matrix):
        for column, filled in enumerate(modules):
            if filled:
                painter.drawRect(
                    column * module_size,
                    row * module_size,
                    module_size,
                    module_size,
                )
    painter.end()
    return QPixmap.fromImage(image)


def _cap_combo_width(combo: QComboBox) -> None:
    """Stop a combo's minimum width from tracking its longest item text.

    WOR-48 P3 — a QComboBox sizes its minimum to the longest item by default,
    so one long "provider:model" id inflates the whole settings page's minimum
    width past the master-detail viewport and clips it. With the policy below
    the closed combo can compress (its text clips at the edge if truly
    squeezed) while the dropdown list still shows every item full-width.
    """
    combo.setSizeAdjustPolicy(
        QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
    )
    combo.setMinimumContentsLength(12)


def _downloaded_whisper_models() -> set[str]:
    """Return local model availability shared with the Mobile config snapshot."""
    from osia.voice.model_inventory import available_whisper_model_sizes

    return available_whisper_model_sizes()


# ── Message bubble ──────────────────────────────────────────────────────────

_BUBBLE_MAX_WIDTH = 360


class _MessageText(QTextBrowser):
    """Selectable message text with native anywhere fallback wrapping."""

    metrics_changed = Signal()

    def __init__(
        self, text: str, *, markdown: bool = False, streaming: bool = False,
    ):
        super().__init__()
        self._markdown = bool(markdown)
        self._streaming = bool(streaming)
        self.setObjectName("msgText")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setReadOnly(True)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.setOpenExternalLinks(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.viewport().setAutoFillBackground(False)
        self.document().setDocumentMargin(0)
        option = self.document().defaultTextOption()
        option.setWrapMode(
            QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
        )
        self.document().setDefaultTextOption(option)
        if self._streaming:
            self.setPlainText(text)
        else:
            self.set_source_text(text)

    def set_source_text(self, text: str) -> None:
        self._streaming = False
        if not self._markdown:
            self.setPlainText(text)
            return
        features = (
            QTextDocument.MarkdownFeature.MarkdownDialectGitHub
            | QTextDocument.MarkdownFeature.MarkdownNoHTML
        )
        self.document().setMarkdown(text, features)

    def append_stream_text(self, text: str) -> None:
        if not text:
            return
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)

    def reset_stream_text(self, text: str) -> None:
        self._streaming = True
        self.setPlainText(text)

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt method name)
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.DevicePixelRatioChange,
        ):
            self.metrics_changed.emit()

    def fit_to_width(self, maximum_width: int) -> None:
        """Constrain the document first, then size the viewport to its height."""

        document = self.document()
        document.setTextWidth(-1)
        natural_width = max(1, math.ceil(document.idealWidth()))
        text_width = max(1, min(int(maximum_width), natural_width))
        document.setTextWidth(text_width)
        text_height = max(
            1,
            math.ceil(document.documentLayout().documentSize().height()),
        )
        self.setFixedSize(text_width, text_height)


class _Bubble(QFrame):
    """One chat message bubble — user (right, violet) or assistant (left)."""

    def __init__(self, role: str, text: str, *, streaming: bool = False):
        super().__init__()
        self.setObjectName("msgBubble")
        self.setProperty("role", role)
        self._streaming = bool(streaming)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(13, 10, 13, 10)

        self._source_text = text or ""
        self._available_width = _BUBBLE_MAX_WIDTH
        label = _MessageText(
            self._source_text,
            markdown=role == "assistant",
            streaming=self._streaming,
        )
        self._label = label
        label.metrics_changed.connect(self._layout_text)
        layout.addWidget(label)

        self.setMaximumWidth(_BUBBLE_MAX_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self._layout_text()

    def add_screenshots(self, conversation_id: str, turn_id: str, records: list[dict]) -> None:
        label = "Ouvrir la capture d’écran" if i18n.get_language() == "fr" else "Open screenshot"
        for record in normalize_screenshots(records):
            try:
                path = screenshot_path(conversation_id, turn_id, record)
                preview = screenshot_preview(conversation_id, turn_id, record)
            except (OSError, ValueError):
                continue
            pixmap = QPixmap()
            if not pixmap.loadFromData(preview):
                continue
            pixmap = pixmap.scaledToWidth(min(185, pixmap.width()), Qt.TransformationMode.SmoothTransformation)
            button = QPushButton()
            button.setObjectName("chatScreenshot")
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIcon(QIcon(pixmap))
            button.setIconSize(pixmap.size())
            button.clicked.connect(lambda _checked=False, image=path: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(image)),
            ))
            self.layout().addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        self._layout_text()

    def set_available_width(self, width: int) -> None:
        width = max(1, min(_BUBBLE_MAX_WIDTH, int(width)))
        if width == self._available_width:
            return
        self._available_width = width
        self.setMaximumWidth(width)
        self._layout_text()

    def _layout_text(self) -> None:
        margins = self.layout().contentsMargins()
        text_width = max(
            1,
            self._available_width - margins.left() - margins.right(),
        )
        self._label.fit_to_width(text_width)
        self.layout().invalidate()
        self.updateGeometry()
        row = self.parentWidget()
        if row is None or row.layout() is None:
            return
        row.layout().invalidate()
        row.updateGeometry()
        host = row.parentWidget()
        if host is not None and host.layout() is not None:
            host.layout().invalidate()
            host.layout().activate()
            row.layout().activate()
            host.updateGeometry()

    def append_text(self, more: str) -> None:
        self.set_text(self._source_text + more)

    def append_stream_text(self, more: str) -> None:
        if not more:
            return
        self._source_text += more
        self._label.append_stream_text(more)
        self._layout_text()

    def reset_stream_text(self, text: str) -> None:
        self._source_text = text
        self._streaming = True
        self._label.reset_stream_text(text)
        self._layout_text()

    def finish_streaming(self) -> None:
        if not self._streaming:
            return
        self._streaming = False
        self._label.set_source_text(self._source_text)
        self._layout_text()

    def set_text(self, text: str) -> None:
        self._streaming = False
        self._source_text = text
        self._label.set_source_text(text)
        self._layout_text()

    def text(self) -> str:
        return self._source_text

# ── Chat page ───────────────────────────────────────────────────────────────

class _PointerStyledButton(QPushButton):
    """Draw hover across the whole button, including child labels."""

    _HOVER_EVENTS = (QEvent.Type.Enter, QEvent.Type.Leave)

    def event(self, event) -> bool:
        if event.type() in self._HOVER_EVENTS:
            self.update()
        return super().event(event)

    def paintEvent(self, _event) -> None:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        if self.underMouse():
            option.state |= QStyle.StateFlag.State_MouseOver
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        painter.end()


class _ComposerButton(_PointerStyledButton):
    """Square composer control with a geometry-centred painted icon."""

    def __init__(self, kind: str):
        super().__init__()
        if kind not in ("attach", "send"):
            raise ValueError(f"Unsupported composer button kind: {kind}")
        self._kind = kind
        self.stop_mode = False
        self.setFixedSize(COMPOSER_BUTTON_SIZE, COMPOSER_BUTTON_SIZE)

    def set_stop_mode(self, enabled: bool) -> None:
        if enabled != self.stop_mode:
            self.stop_mode = enabled
            self.update()

    def _icon_bounds(self) -> QRectF:
        side = float(COMPOSER_ICON_SIZE)
        return QRectF(
            (self.width() - side) / 2.0,
            (self.height() - side) / 2.0,
            side,
            side,
        )

    def _icon_path(self) -> QPainterPath:
        bounds = self._icon_bounds()
        center = bounds.center()
        path = QPainterPath()
        if self.stop_mode:
            path.addRoundedRect(bounds.adjusted(2.5, 2.5, -2.5, -2.5), 1.5, 1.5)
        elif self._kind == "attach":
            path.moveTo(bounds.left() + 2.0, center.y())
            path.lineTo(bounds.right() - 2.0, center.y())
            path.moveTo(center.x(), bounds.top() + 2.0)
            path.lineTo(center.x(), bounds.bottom() - 2.0)
        else:
            path.moveTo(bounds.left() + 2.0, center.y())
            path.lineTo(bounds.right() - 2.0, center.y())
            path.moveTo(bounds.right() - 6.0, bounds.top() + 3.0)
            path.lineTo(bounds.right() - 2.0, center.y())
            path.lineTo(bounds.right() - 6.0, bounds.bottom() - 3.0)
        return path

    def _icon_color(self) -> QColor:
        palette = get_theme_manager().palette
        if not self.isEnabled():
            return palette.color("disabled")
        if self._kind == "send":
            return palette.color("background")
        return palette.color("text", 255 if self.underMouse() else 215)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._kind == "send" and not self.isEnabled() and self.underMouse():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(get_theme_manager().palette.color("primary", 24))
            painter.drawRoundedRect(
                QRectF(self.rect()), COMPOSER_BUTTON_RADIUS, COMPOSER_BUTTON_RADIUS,
            )
        color = self._icon_color()
        pen = QPen(color, 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(color if self.stop_mode else Qt.BrushStyle.NoBrush)
        painter.drawPath(self._icon_path())
        painter.end()


class _ContextMeter(QWidget):
    """Small gray ring for the selected conversation's model context."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(18, 18)
        self._usage = {}
        self._fraction = 0.0
        self.set_usage({})

    def set_usage(self, usage: dict) -> None:
        used, maximum = usage.get("used"), usage.get("maximum")
        french = i18n.get_language() == "fr"
        label = "Contexte" if french else "Context"
        if type(used) is int and used >= 0 and type(maximum) is int and maximum > 0:
            self._fraction = min(1.0, used / maximum)
            counts = f"{used:,} / {maximum:,}"
            if french:
                counts = counts.replace(",", " ")
            label += f" · {counts} " + ("jetons" if french else "tokens")
            if usage.get("estimated"):
                label += " (estimation)" if french else " (estimated)"
            elif usage.get("restored"):
                label += " (dernière mesure connue)" if french else " (last known measurement)"
        else:
            self._fraction = 0.0
            label += " · " + ("usage inconnu" if french else "usage unavailable")
        if usage.get("compacting"):
            label += "\n" + ("Compaction en cours" if french else "Compacting")
        self.setAccessibleName(label)
        self.setToolTip(label)
        if usage != self._usage:
            self._usage = dict(usage)
            self.update()

    def paintEvent(self, _event) -> None:
        # Paint onto the same backing store as the translucent composer.
        # A Quick child is composited separately and cuts a hole through it.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = get_theme_manager().palette
        ring = QRectF(2.5, 2.5, 13, 13)
        painter.setPen(QPen(palette.color("text", 60), 1.5))
        painter.drawEllipse(ring)
        if self._fraction:
            pen = QPen(palette.color("text", 175), 1.5)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(ring, 90 * 16, -round(360 * 16 * self._fraction))
        painter.end()


class _ComposerInput(QTextEdit):
    """Compact multiline editor: Enter submits, Shift+Enter inserts a newline."""

    send_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setFixedHeight(42)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(
            self._fit_document_height,
        )
        self.palette_key_handler = None

    def _fit_document_height(self, size) -> None:
        height = max(42, min(96, math.ceil(size.height()) + 22))
        if self.height() != height:
            self.setFixedHeight(height)

    def text(self) -> str:
        """Compatibility accessor for the former QLineEdit composer."""

        return self.toPlainText()

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt method name)
        if callable(self.palette_key_handler) and self.palette_key_handler(event):
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self.send_requested.emit()
                event.accept()
                return
        super().keyPressEvent(event)


class _AttachmentChip(QFrame):
    """Path-free, removable presentation for one pending draft item."""

    remove_requested = Signal(str)

    def __init__(self, attachment: DraftAttachment) -> None:
        super().__init__()
        self._attachment = attachment
        self._display_name = attachment.display_name
        self.setObjectName("attachmentChip")
        self.setProperty("validation", attachment.validation_state)
        self.setAccessibleName(
            f"{attachment.display_name}, {readable_file_size(attachment.size_bytes)}"
        )
        self.setFixedHeight(34)

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 5, 4)
        row.setSpacing(7)

        kind = QLabel("▣" if attachment.attachment_type == "image" else "▧")
        kind.setObjectName("attachmentKind")
        kind.setAccessibleName(
            i18n.t(
                "chat.attachment_image"
                if attachment.attachment_type == "image"
                else "chat.attachment_file"
            )
        )

        self._name = QLabel()
        self._name.setObjectName("attachmentName")
        self._name.setTextFormat(Qt.TextFormat.PlainText)
        self._name.setMinimumWidth(0)
        self._name.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred,
        )
        # A filename is useful context; the private source directory never is.
        self._name.setToolTip(attachment.display_name)

        size = QLabel(readable_file_size(attachment.size_bytes))
        size.setObjectName("attachmentSize")

        remove = QPushButton("×")
        remove.setObjectName("attachmentRemove")
        remove.setFixedSize(24, 24)
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.setToolTip(
            i18n.t("chat.attachment_remove", name=attachment.display_name)
        )
        remove.setAccessibleName(remove.toolTip())
        remove.clicked.connect(
            lambda _checked=False: self.remove_requested.emit(attachment.draft_id)
        )

        row.addWidget(kind)
        row.addWidget(self._name, 1)
        row.addWidget(size)
        row.addWidget(remove)
        self._refresh_elision()

    def _refresh_elision(self) -> None:
        width = max(40, self._name.width())
        self._name.setText(
            self._name.fontMetrics().elidedText(
                self._display_name, Qt.TextElideMode.ElideMiddle, width,
            )
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt method name)
        super().resizeEvent(event)
        self._refresh_elision()


class _DirectiveChip(QFrame):
    """Removable display-only chip for one structured turn modifier."""

    remove_requested = Signal(str)

    def __init__(self, identity: str, label: str) -> None:
        super().__init__()
        self.setObjectName("directiveChip")
        self.setAccessibleName(label)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 3, 4, 3)
        row.setSpacing(5)
        text = QLabel(label)
        text.setObjectName("directiveChipLabel")
        remove = QPushButton("×")
        remove.setObjectName("directiveChipRemove")
        remove.setFixedSize(22, 22)
        remove.setAccessibleName(
            ("Retirer " if i18n.get_language() == "fr" else "Remove ") + label
        )
        remove.clicked.connect(
            lambda _checked=False: self.remove_requested.emit(identity)
        )
        row.addWidget(text)
        row.addWidget(remove)


def _thinking_display_text(text: str) -> str:
    """Render simple public bold headings without changing stored wording.

    Keep inline/complex Markdown and fenced code literal. This is only used
    by the Thinking detail widget, never by storage, transport or final prose.
    """
    fence = ""
    lines = []
    for line in text.split("\n"):
        stripped = line.lstrip()
        marker = re.match(r"(`{3,}|~{3,})", stripped)
        if marker:
            token = marker.group(1)
            if not fence:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and not stripped[len(token):].strip():
                fence = ""
            lines.append(line)
            continue
        heading = None if fence else re.fullmatch(
            r"( {0,3})\*\*([^*`\[\]<>\\_#~\n]+)\*\*([ \t]*)", line,
        )
        lines.append("".join(heading.groups()) if heading else line)
    return "\n".join(lines)


class _ChatThinkingTrace(QFrame):
    """Compact, real-only public trace bound to one exact Chat run."""

    cancel_requested = Signal(dict)
    _ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,256}$")
    _DETAIL_MAX_HEIGHT = 180

    def __init__(self, *, auto_expand: bool = True) -> None:
        super().__init__()
        self._binding: dict[str, object] = {}
        self._source_payload: dict[str, object] = {}
        self._cancel_pending = False
        self._expanded = auto_expand
        self._final_stream_started = False
        self._auto_collapsed_for_final = False
        self.setObjectName("chatThinkingTrace")
        self.setAccessibleName(i18n.t("chat.thinking.title"))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(2, 1, 2, 2)
        outer.setSpacing(2)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        self._toggle = QPushButton()
        self._toggle.setObjectName("chatThinkingToggle")
        self._toggle.setFlat(True)
        self._toggle.setCheckable(True)
        self._toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle.clicked.connect(self._toggle_expanded)
        self._orbs = ThinkingOrbs(self)
        self._orbs.setToolTip(i18n.t("chat.thinking.title"))
        self._orbs.clicked.connect(self._toggle_expanded)
        header.addWidget(self._orbs, 0)
        header.addWidget(self._toggle, 0)
        header.addStretch(1)
        outer.addLayout(header)

        self._detail = QTextEdit()
        self._detail.setObjectName("chatThinkingDetail")
        self._detail.setReadOnly(True)
        self._detail.setAcceptRichText(False)
        self._detail.setFrameShape(QFrame.Shape.NoFrame)
        self._detail.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self._detail.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._detail.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._detail.setMaximumHeight(0)
        self._detail.hide()
        outer.addWidget(self._detail)
        self._detail_anim = QPropertyAnimation(
            self._detail, b"maximumHeight", self,
        )
        self._detail_anim.setDuration(MOTION.state_ms)
        self._detail_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._detail_anim.finished.connect(self._on_detail_animation_finished)
        self._detail_resize_timer = QTimer(self)
        self._detail_resize_timer.setSingleShot(True)
        self._detail_resize_timer.timeout.connect(self._sync_detail_height)
        self._detail.document().documentLayout().documentSizeChanged.connect(
            lambda _size: self._detail_resize_timer.start(0),
        )
        self._refresh_toggle()

    @property
    def key(self) -> tuple[str, str, str, str]:
        return tuple(
            str(self._binding.get(name) or "")
            for name in ("conversation_id", "request_id", "turn_id", "run_id")
        )

    @property
    def terminal(self) -> bool:
        return bool(self._binding.get("terminal"))

    @property
    def cancelled_terminal(self) -> bool:
        return bool(self._binding.get("cancelled_terminal"))

    @property
    def unfinished(self) -> bool:
        return bool(
            self._binding and not self.terminal and not self._auto_collapsed_for_final
        )

    @property
    def can_cancel(self) -> bool:
        return self.unfinished and not self._cancel_pending

    @classmethod
    def _safe_id(cls, value: object, *, required: bool = True) -> str:
        text = str(value or "")
        if not text and not required:
            return ""
        return text if cls._ID_RE.fullmatch(text) else ""

    @staticmethod
    def _safe_label(value: object, *, maximum: int) -> str:
        text = str(value or "").strip()
        if not text or len(text) > maximum:
            return ""
        if any(ord(char) < 32 or ord(char) == 127 for char in text):
            return ""
        if any(
            ord(char) in {
                0x061C, 0x200E, 0x200F, 0x202A, 0x202B, 0x202C,
                0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069,
            }
            for char in text
        ):
            return ""
        return text

    @staticmethod
    def _safe_summary(value: object) -> str:
        from osia.execution_trace import sanitize_public_reasoning_summary

        return sanitize_public_reasoning_summary(value)

    @classmethod
    def _safe_payload(cls, payload: dict | None) -> dict[str, object]:
        raw = payload if isinstance(payload, dict) else {}
        conversation_id = cls._safe_id(raw.get("conversation_id"))
        request_id = cls._safe_id(raw.get("request_id"))
        turn_id = cls._safe_id(raw.get("turn_id"))
        run_id = cls._safe_id(raw.get("run_id"))
        if not all((conversation_id, request_id, turn_id, run_id)):
            return {}
        safe: dict[str, object] = {
            "conversation_id": conversation_id,
            "request_id": request_id,
            "turn_id": turn_id,
            "run_id": run_id,
            "provider_id": cls._safe_label(
                raw.get("provider_id"), maximum=64,
            ),
            "model_id": cls._safe_label(raw.get("model_id"), maximum=160),
            "effective_reasoning": cls._safe_label(
                raw.get("effective_reasoning"), maximum=64,
            ),
            "assistant_message_id": cls._safe_id(
                raw.get("assistant_message_id"), required=False,
            ),
            "cancel_requested": bool(raw.get("cancel_requested")),
            "outcome_unknown": bool(raw.get("outcome_unknown")),
            "terminal": bool(raw.get("terminal")),
            "cancelled_terminal": False,
            "event_revisions": {},
            "max_sequence": 0,
            "lines": [],
        }
        route_values = tuple(
            str(safe.get(name) or "")
            for name in ("provider_id", "model_id", "effective_reasoning")
        )
        if any(route_values) and not all(route_values):
            return {}
        events = raw.get("snapshot")
        if not isinstance(events, list):
            events = raw.get("events")
        if isinstance(events, list):
            from osia.execution_trace import DISPLAY_SPECS

            latest: dict[str, tuple[int, int, str, bool]] = {}
            terminal = False
            for item in events:
                if not isinstance(item, dict):
                    continue
                if any(
                    str(item.get(name) or "") != str(safe[name])
                    for name in ("conversation_id", "request_id", "turn_id", "run_id")
                ):
                    continue
                if all(route_values) and any(
                    str(item.get(name) or "") != str(safe.get(name) or "")
                    for name in (
                        "provider_id", "model_id", "effective_reasoning",
                    )
                ):
                    continue
                try:
                    sequence = int(item.get("sequence") or 0)
                    revision = int(item.get("revision") or 0)
                except (TypeError, ValueError):
                    continue
                event_id = cls._safe_id(item.get("event_id"))
                kind = str(item.get("kind") or "")
                if not event_id or sequence < 1 or revision < 1:
                    continue
                display = item.get("display")
                display_key = (
                    str(display.get("key") or "")
                    if isinstance(display, dict) else ""
                )
                spec = DISPLAY_SPECS.get(display_key)
                if (
                    item.get("schema_version") != 1
                    or item.get("redaction_class") != "public_ui"
                    or not isinstance(display, dict)
                    or display.get("args") != {}
                    or spec is None or spec[0] != kind
                    or bool(item.get("terminal")) != (kind == "terminal")
                ):
                    continue
                line = ""
                if kind == "public_reasoning_summary":
                    line = cls._safe_summary(item.get("summary"))
                else:
                    if display_key == "execution.terminal.cancelled":
                        safe["cancelled_terminal"] = True
                previous = latest.get(event_id)
                if previous is None or revision > previous[1]:
                    latest[event_id] = (sequence, revision, line, kind == "terminal")
            for value in sorted(latest.values(), key=lambda value: value[0]):
                if value[2]:
                    safe["lines"].append(value[2])
                if value[3]:
                    terminal = True
                    break
            safe["event_revisions"] = {
                event_id: value[1] for event_id, value in latest.items()
            }
            safe["max_sequence"] = max(
                (value[0] for value in latest.values()), default=0,
            )
            safe["terminal"] = bool(safe["terminal"] or terminal)
            return safe
        return {}

    @classmethod
    def merge_payload(cls, previous: dict, incoming: dict) -> dict:
        """Retain validated entries omitted by a compact/recovery snapshot."""
        old = cls._safe_payload(previous)
        new = cls._safe_payload(incoming)
        names = (
            "conversation_id", "request_id", "turn_id", "run_id",
            "provider_id", "model_id", "effective_reasoning",
        )
        if not old or not new or any(old.get(name) != new.get(name) for name in names):
            return incoming
        retained = {}
        for raw, safe in ((previous, old), (incoming, new)):
            for event in raw.get("snapshot", raw.get("events", [])):
                if not isinstance(event, dict):
                    continue
                event_id = event.get("event_id")
                if safe["event_revisions"].get(event_id) != event.get("revision"):
                    continue
                prior = retained.get(event_id)
                if prior and prior.get("kind") == "public_reasoning_summary":
                    summary = cls._safe_summary(event.get("summary"))
                    if event.get("kind") != prior["kind"] or not summary.startswith(prior.get("summary", "")):
                        continue
                if prior is None or event["revision"] > prior["revision"]:
                    retained[event_id] = dict(event)
        merged = dict(incoming)
        merged["snapshot"] = sorted(retained.values(), key=lambda event: event["sequence"])
        return merged

    def apply_trace(self, payload: dict) -> bool:
        safe = self._safe_payload(payload)
        if not safe or (self._binding and self.key != tuple(
            str(safe[name])
            for name in ("conversation_id", "request_id", "turn_id", "run_id")
        )):
            return False
        was_terminal = self.terminal
        if self._binding:
            previous_route = tuple(
                str(self._binding.get(name) or "")
                for name in (
                    "provider_id", "model_id", "effective_reasoning",
                )
            )
            current_route = tuple(
                str(safe.get(name) or "")
                for name in (
                    "provider_id", "model_id", "effective_reasoning",
                )
            )
            if any((*previous_route, *current_route)) and (
                not all(previous_route)
                or not all(current_route)
                or previous_route != current_route
            ):
                return False
            if self.terminal:
                return bool(safe.get("terminal")) and all(
                    int(revision) >= int(
                        (self._binding.get("event_revisions") or {}).get(
                            event_id, 0,
                        )
                    )
                    for event_id, revision in (
                        safe.get("event_revisions") or {}
                    ).items()
                )
            if int(safe.get("max_sequence") or 0) < int(
                self._binding.get("max_sequence") or 0
            ):
                return False
            prior_revisions = self._binding.get("event_revisions") or {}
            for event_id, revision in (safe.get("event_revisions") or {}).items():
                if int(revision) < int(prior_revisions.get(event_id) or 0):
                    return False
        payload = self.merge_payload(self._source_payload, payload)
        safe = self._safe_payload(payload)
        safe["cancel_requested"] = bool(
            safe.get("cancel_requested") or self._cancel_pending
        )
        self._binding = safe
        self._source_payload = dict(payload)
        if safe["cancel_requested"]:
            self._source_payload["cancel_requested"] = True
        self._cancel_pending = bool(safe["cancel_requested"])
        if (
            not was_terminal
            and self.terminal
            and not self._auto_collapsed_for_final
        ):
            self._auto_collapse_for_final()
        detail = _thinking_display_text(
            "\n".join(str(line) for line in safe.get("lines") or ())
        )
        previous_detail = self._detail.toPlainText()
        if detail != previous_detail:
            scrollbar = self._detail.verticalScrollBar()
            previous_scroll = scrollbar.value()
            following = previous_scroll >= scrollbar.maximum() - 4
            if detail.startswith(previous_detail):
                cursor = QTextCursor(self._detail.document())
                cursor.movePosition(QTextCursor.MoveOperation.End)
                cursor.insertText(detail[len(previous_detail):])
            else:
                self._detail.setPlainText(detail)
            scrollbar.setValue(scrollbar.maximum() if following else previous_scroll)
        self._toggle.setEnabled(bool(detail) or not self._auto_collapsed_for_final)
        if not detail:
            self._detail_anim.stop()
            self._detail.hide()
            self._detail.setMaximumHeight(0)
        elif self._expanded:
            self._detail.show()
            self._sync_detail_height()
        self._refresh_toggle()
        return True

    def set_active(self, active: bool) -> None:
        """Project this turn's activity without reviving terminal/cancelled UI."""
        self._orbs.set_active(active and self.can_cancel)
        self._refresh_toggle()

    def mark_inactive(self) -> None:
        self._auto_collapse_for_final()
        self.set_active(False)

    def mark_final_stream_started(self) -> None:
        if self._final_stream_started:
            return
        self._final_stream_started = True

    def mark_completed(self) -> None:
        """Collapse on canonical completion, never on an answer delta."""
        self._auto_collapse_for_final()
        self.set_active(False)

    def _auto_collapse_for_final(self) -> None:
        if self._auto_collapsed_for_final:
            return
        self._auto_collapsed_for_final = True
        self._orbs.set_active(False)
        self._set_expanded(False)

    def retranslate(self) -> None:
        self.setAccessibleName(i18n.t("chat.thinking.title"))
        if self._source_payload:
            self.apply_trace(dict(self._source_payload))
        self._refresh_toggle()

    def _refresh_toggle(self) -> None:
        chevron = "▾" if self._expanded else "▸"
        self._toggle.setText(f"{i18n.t('chat.thinking.title')} {chevron}")
        self._toggle.setAccessibleName(i18n.t("chat.thinking.title"))
        description = i18n.t(
            "chat.thinking.collapse"
            if self._expanded else "chat.thinking.expand"
        )
        settled = self.terminal or self._auto_collapsed_for_final
        has_detail = bool(self._detail.toPlainText())
        self._toggle.setVisible(settled and has_detail)
        self._orbs.setVisible(not settled)
        if self.parentWidget() is not None:
            self.setVisible(not settled or has_detail)
        for control in (self._toggle, self._orbs):
            control.setChecked(self._expanded)
            control.setAccessibleDescription(description)
        self._orbs.setAccessibleName(i18n.t("chat.thinking.title"))

    def _toggle_expanded(self) -> None:
        self._set_expanded(not self._expanded)

    def _detail_content_height(self) -> int:
        margins = self._detail.contentsMargins()
        text_height = math.ceil(self._detail.document().size().height())
        return min(
            self._DETAIL_MAX_HEIGHT, text_height + margins.top() + margins.bottom(),
        )

    def _sync_detail_height(self) -> None:
        if not self._expanded or self._detail.isHidden():
            return
        height = self._detail_content_height()
        if self._detail_anim.state() == QPropertyAnimation.State.Running:
            if self._detail_anim.endValue() != height:
                self._detail_anim.setEndValue(height)
        elif self._detail.maximumHeight() != height:
            self._detail.setMaximumHeight(height)

    def _set_expanded(self, expanded: bool) -> None:
        if self._expanded == expanded:
            return
        self._expanded = expanded
        self._detail_anim.stop()
        if not self._detail.toPlainText():
            self._detail.hide()
            self._detail.setMaximumHeight(0)
            self._refresh_toggle()
            return
        self._detail.show()
        start = self._detail.maximumHeight()
        end = self._detail_content_height() if self._expanded else 0
        if reduced_motion_requested(self):
            self._detail.setMaximumHeight(end)
            if not self._expanded:
                self._detail.hide()
            self._refresh_toggle()
            return
        self._detail_anim.setStartValue(start)
        self._detail_anim.setEndValue(end)
        self._detail_anim.start()
        self._refresh_toggle()

    def _on_detail_animation_finished(self) -> None:
        if not self._expanded:
            self._detail.hide()

    def _request_cancel(self) -> None:
        if not self.can_cancel:
            return
        self._cancel_pending = True
        self._binding["cancel_requested"] = True
        self._source_payload["cancel_requested"] = True
        self.cancel_requested.emit(dict(self._binding))

    def reject_cancel_request(self) -> bool:
        if not self.unfinished or not self._cancel_pending:
            return False
        self._cancel_pending = False
        self._binding["cancel_requested"] = False
        self._source_payload["cancel_requested"] = False
        self.set_active(True)
        return True


@dataclass
class _ComposerDraft:
    text: str = ""
    attachments: list[DraftAttachment] = field(default_factory=list)
    directives: SlashTurnDirectivesV1 = EMPTY_DIRECTIVES


class _ChatPage(QWidget):
    """Scrollable message list + text input row at the bottom."""

    send_text = Signal(str)
    submit_draft = Signal(str, object)
    submit_directive_draft = Signal(str, object, object)
    informational_requested = Signal(str)
    control_requested = Signal()
    context_compaction_requested = Signal()
    execution_cancel_requested = Signal(dict)
    # Kept as a compatibility signal. Selecting a file no longer emits it.
    pick_file = Signal(str, str)
    _BUSY_TEXT = "OSIA is still working in this conversation."
    _FINAL_REPLY_FADE_MS = 260
    _TOOL_WAITING_STATUSES = frozenset({
        "action_starting", "action_in_progress", "waiting_tool_result",
        "waiting_verification", "verifying", "resuming",
        "cancellation_requested",
    })

    def __init__(self):
        super().__init__()
        self._busy = False
        self._tool_status = ""
        self._draft_context: str | None = None
        self._drafts: dict[str | None, _ComposerDraft] = {}
        self._pending_attachments: list[DraftAttachment] = []
        self._directives = EMPTY_DIRECTIVES
        self._motion = MotionController(
            self,
            reduced_motion=lambda: (
                reduced_motion_requested(self) or not self.isVisible()
            ),
        )
        self._stream = DesktopTextStreamController(
            self,
            reduced_motion=lambda: (
                reduced_motion_requested(self) or not self.isVisible()
            ),
        )
        self._stream.text_changed.connect(self._on_stream_text_changed)
        self._stream.completed.connect(self._on_stream_completed)
        self._stream_bubble: _Bubble | None = None
        self._stream_screenshots: tuple[str, str, list[dict]] | None = None
        self._stream_wrap: QWidget | None = None
        self._stream_key: tuple[str, str, str, str] | None = None
        self._stream_binding: dict[str, str] = {}
        self._cancelled_stream_keys: set[tuple[str, str, str, str]] = set()
        self._completed_stream_keys: set[tuple[str, str, str, str]] = set()
        self._stream_finish_error = False
        self._discard_stream_on_complete = False
        self._thinking_widgets: dict[
            tuple[str, str, str, str], _ChatThinkingTrace
        ] = {}
        self._active_thinking_key: tuple[str, str, str, str] | None = None
        self._pending_thinking_widget: _ChatThinkingTrace | None = None
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._scroll_to_bottom)
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Scrollable history
        self._scroll = QScrollArea()
        self._scroll.setObjectName("chatScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        # Reserve a slim gutter so wrapping stays stable as history grows.
        self._scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )

        self._messages_host = QWidget()
        self._messages_host.setObjectName("chatHost")
        self._messages_layout = QVBoxLayout(self._messages_host)
        self._messages_layout.setContentsMargins(12, 12, 7, 12)
        self._messages_layout.setSpacing(10)
        self._messages_layout.addStretch(1)
        self._context_notices: dict[str, QLabel] = {}
        self._compaction_progress: QLabel | None = None
        self._scroll.setWidget(self._messages_host)
        self._syncing_bubble_geometry = False
        self._scroll.viewport().installEventFilter(self)
        outer.addWidget(self._scroll, 1)

        # Input row
        input_wrap = QFrame()
        input_wrap.setObjectName("inputWrap")
        input_layout = QVBoxLayout(input_wrap)
        input_layout.setContentsMargins(8, 5, 8, 5)
        input_layout.setSpacing(5)

        self._slash_palette = SlashCommandPalette()
        settings = load_settings() or {}
        self._slash_palette.set_context(
            locale=i18n.get_language(),
            provider_id=str(settings.get("selected_model_provider") or ""),
        )
        self._slash_palette.item_selected.connect(self._on_slash_selection)
        input_layout.addWidget(self._slash_palette)

        self._notice = QLabel("")
        self._notice.setObjectName("chatNotice")
        self._notice.setWordWrap(True)
        self._notice.hide()
        self._notice_timer.timeout.connect(self._notice.hide)
        input_layout.addWidget(self._notice)

        self._directive_host = QFrame()
        self._directive_host.setObjectName("directiveHost")
        self._directive_layout = QGridLayout(self._directive_host)
        self._directive_layout.setContentsMargins(0, 0, 0, 0)
        self._directive_layout.setHorizontalSpacing(4)
        self._directive_layout.setVerticalSpacing(4)
        self._directive_host.hide()
        input_layout.addWidget(self._directive_host)

        self._attachment_scroll = QScrollArea()
        self._attachment_scroll.setObjectName("attachmentScroll")
        self._attachment_scroll.setWidgetResizable(True)
        self._attachment_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._attachment_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._attachment_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._attachment_scroll.setMaximumHeight(76)
        self._attachment_host = QWidget()
        self._attachment_host.setObjectName("attachmentHost")
        self._attachment_layout = QVBoxLayout(self._attachment_host)
        self._attachment_layout.setContentsMargins(0, 0, 0, 0)
        self._attachment_layout.setSpacing(4)
        self._attachment_scroll.setWidget(self._attachment_host)
        self._attachment_scroll.hide()
        input_layout.addWidget(self._attachment_scroll)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        self._file_btn = _ComposerButton("attach")
        self._file_btn.setObjectName("iconBtn")
        self._file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._file_btn.setToolTip(i18n.t("chat.attach_file"))
        self._file_btn.setAccessibleName(i18n.t("chat.attach_file"))
        self._file_btn.clicked.connect(self._on_pick_file)

        self._input = _ComposerInput()
        self._input.setObjectName("chatInput")
        self._input.setPlaceholderText(i18n.t("chat.input_placeholder"))
        self._input.setAccessibleName(i18n.t("chat.input_placeholder"))
        self._input.send_requested.connect(self._on_send)
        self._input.palette_key_handler = self._slash_palette.handle_key

        self._send_btn = _ComposerButton("send")
        self._send_btn.setObjectName("sendBtn")
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.clicked.connect(self._on_composer_action)
        self._context_meter = _ContextMeter()
        self._input.textChanged.connect(self._on_input_changed)
        self._input.cursorPositionChanged.connect(self._update_composer_palette)
        self._sync_send_state()

        row.addWidget(self._file_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self._input, 1)
        row.addWidget(self._context_meter, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self._send_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        input_layout.addLayout(row)
        outer.addWidget(input_wrap)

        # Re-translate the input chrome on language change.
        i18n.add_listener(self._retranslate)
        self.destroyed.connect(lambda: i18n.remove_listener(self._retranslate))

    def _retranslate(self) -> None:
        self._file_btn.setToolTip(i18n.t("chat.attach_file"))
        self._file_btn.setAccessibleName(i18n.t("chat.attach_file"))
        self._apply_composer_state()
        self._input.setAccessibleName(i18n.t("chat.input_placeholder"))
        self._context_meter.set_usage(self._context_meter._usage)
        self._sync_send_state()
        self._rebuild_attachment_chips()
        self._rebuild_directive_chips()
        for trace in self._thinking_widgets.values():
            trace.retranslate()

    # ── Public API ────────────────────────────────────────────────────────

    def pending_attachments(self) -> tuple[DraftAttachment, ...]:
        return tuple(self._pending_attachments)

    def set_draft_context(self, conversation_id: str | None) -> None:
        """Save and restore text plus attachments for one conversation."""

        if conversation_id == self._draft_context:
            return
        self._slash_palette.close_palette()
        self._save_current_draft()
        self._draft_context = conversation_id
        self._context_meter.set_usage({})
        settings = load_settings() or {}
        self._slash_palette.set_context(
            locale=i18n.get_language(),
            provider_id=str(settings.get("selected_model_provider") or ""),
            conversation_id=str(conversation_id or ""),
        )
        self._load_current_draft()

    def bind_unbound_draft(self, conversation_id: str) -> None:
        """Move the pre-first-message draft onto its lazily created chat."""

        if not conversation_id or None not in self._drafts:
            return
        self._save_current_draft()
        unbound = self._drafts.pop(None)
        self._drafts[conversation_id] = unbound
        self._draft_context = conversation_id
        self._load_current_draft()

    def discard_draft(self, conversation_id: str | None) -> None:
        self._drafts.pop(conversation_id, None)
        if self._draft_context == conversation_id:
            self._input.clear()
            self._pending_attachments = []
            self._directives = EMPTY_DIRECTIVES
            self._rebuild_attachment_chips()
            self._rebuild_directive_chips()
            self._sync_send_state()

    def accept_draft_submission(self, attachment_ids) -> bool:
        expected = tuple(item.draft_id for item in self._pending_attachments)
        if expected != tuple(attachment_ids or ()):
            return False
        self._input.clear()
        self._pending_attachments = []
        self._directives = EMPTY_DIRECTIVES
        self._drafts.pop(self._draft_context, None)
        self._rebuild_attachment_chips()
        self._rebuild_directive_chips()
        self._sync_send_state()
        self._input.setFocus()
        return True

    def mark_draft_failure(self, error: DesktopAttachmentError) -> None:
        affected = error.attachment_id
        for item in self._pending_attachments:
            if affected is None or item.draft_id == affected:
                item.validation_state = "error"
                item.error_code = error.code
        self._rebuild_attachment_chips()
        self.show_notice(self._attachment_error_text(error), duration_ms=7000)

    def show_attachment_error(self, error: DesktopAttachmentError) -> None:
        self.mark_draft_failure(error)

    def _save_current_draft(self) -> None:
        text = self._input.toPlainText()
        if text or self._pending_attachments or not self._directives.is_empty:
            self._drafts[self._draft_context] = _ComposerDraft(
                text=text,
                attachments=list(self._pending_attachments),
                directives=self._directives,
            )
        else:
            self._drafts.pop(self._draft_context, None)

    def _load_current_draft(self) -> None:
        draft = self._drafts.get(self._draft_context, _ComposerDraft())
        self._input.blockSignals(True)
        self._input.setPlainText(draft.text)
        self._input.blockSignals(False)
        self._pending_attachments = list(draft.attachments)
        self._directives = draft.directives
        if self._directives.model_override is not None:
            self._slash_palette.set_context(
                locale=i18n.get_language(),
                provider_id=self._directives.model_override.provider_id,
                conversation_id=str(self._draft_context or ""),
            )
        self._rebuild_attachment_chips()
        self._rebuild_directive_chips()
        self._sync_send_state()

    def accept_directive_submission(self, attachment_ids=()) -> bool:
        expected = tuple(item.draft_id for item in self._pending_attachments)
        if expected != tuple(attachment_ids or ()):
            return False
        self._input.clear()
        self._pending_attachments = []
        self._directives = EMPTY_DIRECTIVES
        self._drafts.pop(self._draft_context, None)
        self._rebuild_attachment_chips()
        self._rebuild_directive_chips()
        self._sync_send_state()
        self._input.setFocus()
        return True

    def _composer_mention(self):
        cursor = self._input.textCursor()
        line = cursor.block().text()
        if cursor.hasSelection() or "@" not in line:
            return None, 0
        prefix = line.encode("utf-16-le")[:cursor.positionInBlock() * 2].decode(
            "utf-16-le", errors="ignore",
        )
        mention = conversation_mention(prefix)
        size = len(prefix[mention.start:].encode("utf-16-le")) // 2 if mention else 0
        return mention, size

    def _update_composer_palette(self) -> None:
        mention, _size = self._composer_mention()
        self._slash_palette.update_from_text(
            self._input.toPlainText(), enabled=not self._busy,
            mention_query=mention.query if mention else None,
        )

    def _on_input_changed(self) -> None:
        self._update_composer_palette()
        self._sync_send_state()

    def _on_slash_selection(self, row: dict) -> None:
        handler = str(row.get("handler_contract") or "")
        selection_type = str(row.get("selection_type") or "")
        next_directives = self._directives
        mention_size = 0
        if handler == "compact_conversation_context_v1":
            self._request_context_compaction(consume_palette_prefix(self._input.text()))
            return
        if handler == "toggle_conversation_control_v1":
            self._input.setPlainText(consume_palette_prefix(self._input.text()))
            self.control_requested.emit()
            self._input.setFocus()
            return
        if handler in {
            "show_safe_status_v1",
            "show_available_help_v1",
        }:
            command_id = str(row.get("id") or "")
            remaining = consume_palette_prefix(self._input.text())
            if not self._directives.is_empty or remaining.strip():
                self.show_notice(
                    "Les commandes d’information doivent être utilisées seules."
                    if i18n.get_language() == "fr" else
                    "Informational commands must be used alone."
                )
                self._slash_palette.close_palette()
                return
            self._input.setPlainText(remaining)
            self.informational_requested.emit(command_id)
            return
        if handler == "set_current_web_requirement_v1":
            next_directives = replace(
                next_directives,
                capability_requirements=CapabilityRequirements(current_web=True),
            )
        elif handler == "select_connector_hint_v1":
            next_directives = replace(
                next_directives,
                connector_hints=(ConnectorHint(str(row["connector_id"])),),
            )
        elif selection_type == "model":
            if row.get("remove_override") is True:
                next_directives = replace(
                    next_directives, model_override=None, reasoning_override=None,
                )
                settings = load_settings() or {}
                self._slash_palette.set_context(
                    locale=i18n.get_language(),
                    provider_id=str(settings.get("selected_model_provider") or ""),
                    conversation_id=str(self._draft_context or ""),
                )
            else:
                next_directives = replace(
                    next_directives,
                    model_override=ModelOverride(
                        str(row["provider_id"]), str(row["model_id"]),
                    ),
                    reasoning_override=str(row["reasoning_level"]),
                )
                self._slash_palette.set_context(
                    locale=i18n.get_language(),
                    provider_id=str(row["provider_id"]),
                    conversation_id=str(self._draft_context or ""),
                )
        elif selection_type == "conversation":
            mention, mention_size = self._composer_mention()
            if mention is None:
                return
            next_directives = replace(
                next_directives,
                conversation_refs=(ConversationRef(
                    str(row["conversation_id"]),
                    str(row.get("display_title") or "")[:120],
                    str(row.get("display_project") or "")[:80],
                ),),
            )
        elif selection_type == "skill":
            next_directives = replace(
                next_directives, skill_name=str(row["skill_name"]), skill_creator=False,
            )
        elif handler == "create_skill_for_turn_v1":
            next_directives = replace(
                next_directives, skill_name=None, skill_creator=True,
            )
        else:
            return
        try:
            next_directives._validate_bounds()
        except SlashDirectiveError as error:
            self.show_notice(error.message(i18n.get_language()))
            return
        self._directives = next_directives
        if mention_size:
            cursor = self._input.textCursor()
            cursor.setPosition(cursor.position() - mention_size, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            self._input.setTextCursor(cursor)
        else:
            self._input.setPlainText(consume_palette_prefix(self._input.text()))
            self._input.moveCursor(QTextCursor.MoveOperation.End)
        self._rebuild_directive_chips()
        self._sync_send_state()
        self._input.setFocus()
        if handler == "create_skill_for_turn_v1" and not self._input.text().strip():
            self.show_notice(
                "Décris le skill que tu veux créer."
                if i18n.get_language() == "fr" else "Describe the skill you want to create."
            )

    def _directive_rows(self) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = []
        if self._directives.connector_hints:
            value = self._directives.connector_hints[0].connector_id
            rows.append(("connector", "/gmail" if value == "gmail-rest" else f"/{value}"))
        if self._directives.capability_requirements.current_web:
            rows.append(("web", "/web"))
        if self._directives.conversation_refs:
            ref = self._directives.conversation_refs[0]
            rows.append(("conversation", ref.display_title or "/conversation"))
        if self._directives.model_override is not None:
            label = self._directives.model_override.model_id
            if (level := self._directives.reasoning_override) is not None:
                key = "reasoning.default" if level == "auto" else f"reasoning.{level}"
                translated = i18n.t(key)
                label += f" · {level.title() if translated == key else translated}"
            rows.append(("model", label))
        if self._directives.skill_name is not None:
            rows.append(("skill", self._directives.skill_name[:-3]))
        if self._directives.skill_creator:
            rows.append(("skillcreator", "/skillcreator"))
        return rows

    def _rebuild_directive_chips(self) -> None:
        while self._directive_layout.count():
            item = self._directive_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for index, (identity, label) in enumerate(self._directive_rows()):
            chip = _DirectiveChip(identity, label)
            chip.remove_requested.connect(self._remove_directive)
            self._directive_layout.addWidget(chip, index // 2, index % 2)
        self._directive_host.setVisible(not self._directives.is_empty)

    def _remove_directive(self, identity: str) -> None:
        changes = {
            "connector": {"connector_hints": ()},
            "web": {"capability_requirements": CapabilityRequirements()},
            "conversation": {"conversation_refs": ()},
            "model": {"model_override": None, "reasoning_override": None},
            "skill": {"skill_name": None},
            "skillcreator": {"skill_creator": False},
        }.get(identity)
        if changes is None:
            return
        self._directives = replace(self._directives, **changes)
        if identity == "model":
            settings = load_settings() or {}
            self._slash_palette.set_context(
                locale=i18n.get_language(),
                provider_id=str(settings.get("selected_model_provider") or ""),
                conversation_id=str(self._draft_context or ""),
            )
        self._rebuild_directive_chips()
        self._sync_send_state()

    def _rebuild_attachment_chips(self) -> None:
        while self._attachment_layout.count():
            layout_item = self._attachment_layout.takeAt(0)
            widget = layout_item.widget()
            if widget is not None:
                widget.deleteLater()
        for attachment in self._pending_attachments:
            chip = _AttachmentChip(attachment)
            chip.remove_requested.connect(self._remove_attachment)
            self._attachment_layout.addWidget(chip)
        self._attachment_scroll.setVisible(bool(self._pending_attachments))

    def _remove_attachment(self, draft_id: str) -> None:
        self._pending_attachments = [
            item for item in self._pending_attachments
            if item.draft_id != draft_id
        ]
        self._rebuild_attachment_chips()
        self._sync_send_state()
        self._input.setFocus()

    @staticmethod
    def _attachment_error_text(error: DesktopAttachmentError) -> str:
        key = {
            "missing_file": "chat.attachment_error_missing",
            "not_regular_file": "chat.attachment_error_regular",
            "empty_file": "chat.attachment_error_empty",
            "unreadable_file": "chat.attachment_error_unreadable",
            "changed_file": "chat.attachment_error_changed",
            "unsupported_provider": "chat.attachment_error_provider",
            "unsupported_model": "chat.attachment_error_model",
            "unsupported_mime": "chat.attachment_error_mime",
            "provider_size_limit": "chat.attachment_error_size",
            "too_many_images": "chat.attachment_error_count",
            "resource_limit": "chat.attachment_error_resources",
        }.get(error.code, "chat.attachment_error_invalid")
        return i18n.t(
            key,
            name=error.display_name or i18n.t("chat.attachment_file"),
            provider=error.provider or "",
            model=error.model or "",
        )

    def clear_messages(self) -> None:
        self._context_notices.clear()
        self._compaction_progress = None
        self._stream_screenshots = None
        self._stream.clear()
        self._stream_bubble = None
        self._stream_wrap = None
        self._stream_key = None
        self._stream_binding = {}
        self._stream_finish_error = False
        self._discard_stream_on_complete = False
        self._motion.settle()
        self._thinking_widgets.clear()
        self._active_thinking_key = None
        self._pending_thinking_widget = None
        self._sync_send_state()
        # Keep the trailing stretch and hide removed widgets immediately.
        while self._messages_layout.count() > 1:
            item = self._messages_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()

    def set_messages(self, messages: list[dict]) -> None:
        self.clear_messages()
        # Keep only real user/assistant turns with visible text once tool
        # artifacts (tool_call blocks, bare {"tool": ...} JSON, reasoning
        # blocks…) are stripped. Messages that come back empty are dropped
        # entirely — an empty bubble renders as a phantom thin violet line.
        renderable = []
        for m in messages:
            from osia.conversation_context import context_compaction_notice

            notice = context_compaction_notice(m)
            if notice:
                renderable.append(("system", notice["content"], m))
                continue
            if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
                continue
            text = _display_text(m.get("content"))
            if text:
                renderable.append((m["role"], text, m))
        if not renderable:
            return
        try:
            for role, text, message in renderable:
                if role == "system":
                    self.sync_context_notices([message])
                    continue
                trace = message.get("_execution_trace_v1")
                if role == "assistant" and isinstance(trace, dict):
                    historical = dict(trace)
                    historical.setdefault(
                        "conversation_id", message.get("_conversation_id"),
                    )
                    historical.setdefault(
                        "request_id", message.get("_request_id"),
                    )
                    historical.setdefault("turn_id", message.get("_turn_id"))
                    historical.setdefault(
                        "run_id", historical.get("turn_id"),
                    )
                    historical.setdefault(
                        "assistant_message_id", message.get("_message_id"),
                    )
                    self.set_thinking_trace(historical, historical=True)
                created = self._append_bubble(role, text, appearance_ms=0)
                if created and role == "assistant" and message.get("_screenshots"):
                    created[1].add_screenshots(
                        str(message.get("_conversation_id") or ""),
                        str(message.get("_turn_id") or ""), message["_screenshots"],
                    )
            self._scroll_timer.start(0)
        except RuntimeError:
            pass

    def append_message(self, role: str, text: str) -> None:
        # Strip tool artifacts before display; skip the message entirely if
        # nothing visible remains (empty bubble = phantom violet line).
        text = _display_text(text)
        if not text:
            return
        self._append_bubble(role, text)
        self._scroll_timer.start(0)

    def _context_notice_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("chatNotice")
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._messages_layout.insertWidget(self._messages_layout.count() - 1, label)
        return label

    def set_context_compacting(self, compacting: bool) -> None:
        if compacting:
            if self._compaction_progress is None:
                self._compaction_progress = self._context_notice_label("")
                self._compaction_progress.setProperty("contextCompactionProgress", True)
                self._scroll_timer.start(0)
            self._compaction_progress.setText(
                "Compaction en cours…" if i18n.get_language() == "fr" else "Compacting context…"
            )
        elif self._compaction_progress is not None:
            label, self._compaction_progress = self._compaction_progress, None
            self._messages_layout.removeWidget(label)
            label.hide()
            label.deleteLater()

    def sync_context_notices(self, messages: list[dict]) -> None:
        from osia.conversation_context import context_compaction_notice

        for message in messages:
            notice = context_compaction_notice(message)
            if not notice or not notice["message_id"]:
                continue
            key = notice["message_id"]
            if key not in self._context_notices:
                self._context_notices[key] = self._context_notice_label(notice["content"])
                self._scroll_timer.start(0)
            else:
                self._context_notices[key].setText(notice["content"])

    @classmethod
    def _binding_key(
        cls, binding: dict | None,
    ) -> tuple[str, str, str, str] | None:
        raw = binding if isinstance(binding, dict) else {}
        conversation_id = _ChatThinkingTrace._safe_id(raw.get("conversation_id"))
        request_id = _ChatThinkingTrace._safe_id(raw.get("request_id"))
        turn_id = _ChatThinkingTrace._safe_id(raw.get("turn_id"))
        run_id = _ChatThinkingTrace._safe_id(raw.get("run_id"))
        if not all((conversation_id, request_id, turn_id, run_id)):
            return None
        return conversation_id, request_id, turn_id, run_id

    def begin_turn(self, binding: dict) -> bool:
        """Tombstone prior active presentation before accepting a new turn."""

        key = self._binding_key(binding)
        route = {
            "provider_id": _ChatThinkingTrace._safe_label(
                (binding or {}).get("provider_id"), maximum=64,
            ),
            "model_id": _ChatThinkingTrace._safe_label(
                (binding or {}).get("model_id"), maximum=160,
            ),
            "effective_reasoning": _ChatThinkingTrace._safe_label(
                (binding or {}).get("effective_reasoning"), maximum=64,
            ),
        }
        if key is None or not all(route.values()):
            return False
        if key in self._completed_stream_keys:
            return False
        if key in self._cancelled_stream_keys:
            trace = self._thinking_widgets.get(key)
            if trace is None or not trace.cancelled_terminal:
                return False
        same_stream = self._stream_key == key
        if same_stream and self._stream_binding != route:
            return False
        if self._active_thinking_key not in (None, key):
            previous = self._thinking_widgets.get(self._active_thinking_key)
            if previous is not None:
                previous.mark_inactive()
        if self._stream_key not in (None, key):
            if self._stream_key in self._cancelled_stream_keys:
                self._stream.clear()
                self._discard_stream_bubble()
            elif self._stream.provider_complete:
                # A completed reveal has already detached its bubble while the
                # controller intentionally retains the canonical final.  Do
                # not flush that retained target again for the next turn: the
                # text_changed signal would create a new bubble containing the
                # previous answer.  Only an in-progress final reveal still
                # needs one last flush into its existing turn-A bubble.
                if self._stream.active or self._stream_bubble is not None:
                    self._stream.cancel(flush=True)
                else:
                    self._stream.clear()
            else:
                self._stream.clear()
                self._discard_stream_bubble()
        self._active_thinking_key = key
        self._stream_key = key
        self._stream_binding = route
        if not same_stream:
            self._stream.begin()
        if key not in self._thinking_widgets:
            self.set_thinking_trace({**dict(binding), "snapshot": []})
        else:
            self._sync_send_state()
        return True

    def set_thinking_trace(
        self, payload: dict | None, *, historical: bool = False,
    ) -> bool:
        """Render a validated trace without projecting another turn as active."""

        safe = _ChatThinkingTrace._safe_payload(payload)
        if not safe:
            return False
        scroll_bar = self._scroll.verticalScrollBar()
        following = scroll_bar.value() >= scroll_bar.maximum() - 24
        key = tuple(
            str(safe[name])
            for name in ("conversation_id", "request_id", "turn_id", "run_id")
        )
        widget = self._thinking_widgets.get(key)
        if not historical and self._active_thinking_key not in (None, key):
            return False
        if widget is None:
            if historical is False and self._active_thinking_key is None:
                self._active_thinking_key = key
            widget = _ChatThinkingTrace(auto_expand=not historical)
            if not widget.apply_trace(payload):
                widget.deleteLater()
                return False
            widget.cancel_requested.connect(self.execution_cancel_requested.emit)
            self._messages_layout.insertWidget(
                self._messages_layout.count() - 1, widget,
            )
            self._thinking_widgets[key] = widget
            self._pending_thinking_widget = widget
        elif not widget.apply_trace(payload):
            return False
        if historical:
            widget.mark_inactive()
        elif widget.terminal:
            widget.set_active(False)
            if self._active_thinking_key == key:
                self._active_thinking_key = None
        else:
            widget.set_active(not bool(safe.get("cancel_requested")))
            self._active_thinking_key = key
        self._sync_send_state()
        if following:
            self._scroll_timer.start(0)
        return True

    def _accept_stream_binding(self, binding: dict | None) -> bool:
        if binding is None:
            return False
        key = self._binding_key(binding)
        if key is None:
            return False
        if key in self._completed_stream_keys:
            return False
        if key in self._cancelled_stream_keys:
            trace = self._thinking_widgets.get(key)
            if trace is None or not trace.cancelled_terminal:
                return False
        if self._stream_key not in (None, key):
            return False
        if self._active_thinking_key not in (None, key):
            return False
        supplied_route = {
            "provider_id": _ChatThinkingTrace._safe_label(
                (binding or {}).get("provider_id"), maximum=64,
            ),
            "model_id": _ChatThinkingTrace._safe_label(
                (binding or {}).get("model_id"), maximum=160,
            ),
            "effective_reasoning": _ChatThinkingTrace._safe_label(
                (binding or {}).get("effective_reasoning"), maximum=64,
            ),
        }
        if supplied_route != self._stream_binding:
            return False
        self._stream_key = key
        return True

    def append_assistant_stream_chunk(
        self, text: str, binding: dict | None = None,
    ) -> bool:
        """Extend the active assistant target with one cleaned sentence chunk."""
        if not self._accept_stream_binding(binding):
            return False
        chunk = _display_text(text)
        if chunk:
            key = self._binding_key(binding)
            trace = self._thinking_widgets.get(key) if key is not None else None
            if trace is not None:
                trace.mark_final_stream_started()
        self._stream.append_chunk(chunk, separator=" ")
        return True

    def finalize_assistant_stream(
        self, text: str, binding: dict | None = None,
    ) -> bool:
        """Mark provider completion and progressively drain the canonical final."""
        if not self._accept_stream_binding(binding):
            return False
        final = _display_text(text)
        trace = self._thinking_widgets.get(self._binding_key(binding))
        if trace is not None:
            trace.mark_completed()
        self._sync_send_state()
        self._stream_finish_error = False
        self._discard_stream_on_complete = not bool(final)
        if not final:
            if self._stream.active or self._stream_bubble is not None:
                self._stream.finalize("")
            return True
        if not self._stream.active and self._stream_bubble is None:
            self._stream.begin()
        screenshots = normalize_screenshots((binding or {}).get("screenshots"))
        if screenshots:
            self._stream_screenshots = (
                str(binding["conversation_id"]), str(binding["turn_id"]), screenshots,
            )
        self._stream.finalize(final)
        return True

    def fail_assistant_stream(
        self, text: str, binding: dict | None = None,
    ) -> bool:
        if not self._accept_stream_binding(binding):
            return False
        error = _display_text(text)
        trace = self._thinking_widgets.get(self._binding_key(binding))
        if trace is not None:
            trace.mark_completed()
        self._sync_send_state()
        if not error:
            self.cancel_assistant_stream(flush=True)
            return True
        self._stream_finish_error = True
        self._discard_stream_on_complete = False
        if not self._stream.active and self._stream_bubble is None:
            self._stream.begin()
        self._stream.error(error)
        return True

    def cancel_assistant_stream(self, *, flush: bool = True) -> None:
        if not flush and self._stream_key is not None:
            self._cancelled_stream_keys.add(self._stream_key)
        self._discard_stream_on_complete = not flush
        self._stream.cancel(flush=flush)

    def tombstone_cancelled_turn(self, binding: dict) -> bool:
        key = self._binding_key(binding)
        if key is None:
            return False
        self._cancelled_stream_keys.add(key)
        trace = self._thinking_widgets.get(key)
        if trace is not None:
            trace.mark_inactive()
        if self._active_thinking_key == key:
            self._active_thinking_key = None
        self._sync_send_state()
        return True

    # ── Internals ─────────────────────────────────────────────────────────

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if not self._busy:
            self._tool_status = ""
        self._apply_composer_state()
        self._sync_send_state()

    def set_tool_status(self, status: str) -> None:
        safe = str(status or "")
        self._tool_status = (
            safe if safe in self._TOOL_WAITING_STATUSES else ""
        )
        if self._tool_status:
            self._busy = True
        self._apply_composer_state()
        self._sync_send_state()

    def _apply_composer_state(self) -> None:
        waiting = bool(
            self._busy and self._tool_status in self._TOOL_WAITING_STATUSES
        )
        self._input.setEnabled(not self._busy or waiting)
        self._file_btn.setEnabled(not self._busy)
        if self._busy:
            self._slash_palette.close_palette()
        key = {
            "action_starting": "chat.tool_action_starting",
            "action_in_progress": "chat.tool_action_in_progress",
            "waiting_tool_result": "chat.tool_waiting",
            "waiting_verification": "chat.tool_waiting",
            "verifying": "chat.tool_verifying",
            "resuming": "chat.tool_resuming",
            "cancellation_requested": "chat.tool_cancelling",
        }.get(self._tool_status)
        if key:
            label = i18n.t(key)
            self._input.setPlaceholderText(label)
            self._notice.setText(label)
            self._notice.show()
        else:
            self._input.setPlaceholderText(
                self._BUSY_TEXT if self._busy else i18n.t("chat.input_placeholder")
            )
            self._notice.hide()

    def _sync_send_state(self, _text: str | None = None) -> None:
        trace = self._composer_turn()
        stop_mode = trace is not None
        text = self._input.toPlainText().strip()
        waiting = bool(
            self._busy and self._tool_status in self._TOOL_WAITING_STATUSES
        )
        if trace is not None:
            enabled = trace.can_cancel
        else:
            enabled = (
                (not self._busy and bool(text or self._pending_attachments))
                or (waiting and bool(text) and len(text) <= 160)
            )
        self._send_btn.set_stop_mode(stop_mode)
        label = i18n.t("chat.thinking.stop" if stop_mode else "chat.send")
        self._send_btn.setToolTip(label)
        self._send_btn.setAccessibleName(label)
        self._send_btn.setEnabled(enabled)
        self._send_btn.setCursor(
            Qt.CursorShape.ArrowCursor
            if not enabled else Qt.CursorShape.PointingHandCursor
        )

    def _composer_turn(self) -> _ChatThinkingTrace | None:
        key = self._active_thinking_key
        if key is None or self._draft_context not in (None, key[0]):
            return None
        trace = self._thinking_widgets.get(key)
        return trace if trace is not None and trace.unfinished else None

    def _on_composer_action(self) -> None:
        if not self._send_btn.stop_mode:
            self._on_send()
            return
        trace = self._composer_turn()
        if trace is not None:
            trace._request_cancel()
        self._sync_send_state()

    def show_notice(self, text: str, *, duration_ms: int = 2600) -> None:
        self._notice.setText(text)
        self._notice.show()
        self._motion.fade_in(self._notice, MOTION.state_ms)
        self._notice_timer.start(max(0, int(duration_ms)))

    def _append_bubble(
        self, role: str, text: str, *, streaming: bool = False,
        appearance_ms: int = MOTION.appearance_ms,
    ) -> tuple[QWidget, _Bubble] | None:
        # Defense in depth: never create a bubble (or its wrapper row
        # widget) for empty text — a blank QFrame collapses into a thin
        # violet line in the chat.
        if not text or not str(text).strip():
            return None
        if role == "assistant" and self._pending_thinking_widget is not None:
            self._messages_layout.removeWidget(self._pending_thinking_widget)
            self._messages_layout.insertWidget(
                self._messages_layout.count() - 1, self._pending_thinking_widget,
            )
            self._pending_thinking_widget = None
        bubble = _Bubble(role, text, streaming=streaming)
        bubble.set_available_width(self._maximum_bubble_width())
        # Insert just before the trailing stretch so the chat grows down.
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if role == "user":
            row.addStretch(1)
            row.addWidget(bubble)
        else:
            row.addWidget(bubble)
            row.addStretch(1)
        wrap = QWidget()
        wrap.setLayout(row)
        # Insert before the trailing stretch.
        self._messages_layout.insertWidget(
            self._messages_layout.count() - 1, wrap
        )
        self._fit_messages_host_to_viewport()
        if appearance_ms:
            wrap.show()
            self._motion.fade_in(wrap, appearance_ms)
        return wrap, bubble

    def _maximum_bubble_width(self) -> int:
        # The viewport already excludes its frame and any visible scrollbar.
        # The history margins are the only horizontal space between it and a
        # bubble row. Bubble padding stays inside this returned maximum.
        margins = self._messages_layout.contentsMargins()
        usable = (
            self._scroll.viewport().width()
            - margins.left()
            - margins.right()
        )
        return max(1, min(_BUBBLE_MAX_WIDTH, usable))

    def _fit_messages_host_to_viewport(self) -> None:
        self._messages_layout.invalidate()
        self._messages_layout.activate()
        viewport_width = self._scroll.viewport().width()
        if self._messages_host.width() != viewport_width:
            self._messages_host.resize(
                viewport_width, self._messages_host.height()
            )
        self._messages_host.updateGeometry()

    def _sync_bubble_geometry(self) -> None:
        if self._syncing_bubble_geometry:
            return
        self._syncing_bubble_geometry = True
        try:
            maximum = self._maximum_bubble_width()
            for bubble in self._messages_host.findChildren(_Bubble):
                bubble.set_available_width(maximum)
            self._fit_messages_host_to_viewport()
        finally:
            self._syncing_bubble_geometry = False

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt method name)
        if (
            watched is self._scroll.viewport()
            and event.type() == QEvent.Type.Resize
        ):
            self._sync_bubble_geometry()
        return super().eventFilter(watched, event)

    def _on_stream_text_changed(self, text: str) -> None:
        if self._stream_bubble is None:
            if not text:
                return
            appearance_ms = (
                self._FINAL_REPLY_FADE_MS
                if self._stream.provider_complete and not self._stream_finish_error
                else MOTION.appearance_ms
            )
            created = self._append_bubble(
                "assistant", text, streaming=True, appearance_ms=appearance_ms,
            )
            if created is None:
                return
            self._stream_wrap, self._stream_bubble = created
            self._stream_bubble.setProperty("streaming", True)
            self._stream_bubble.style().unpolish(self._stream_bubble)
            self._stream_bubble.style().polish(self._stream_bubble)
        else:
            displayed = self._stream_bubble.text()
            if text.startswith(displayed):
                self._stream_bubble.append_stream_text(text[len(displayed):])
            elif text != displayed:
                self._stream_bubble.reset_stream_text(text)
        self._scroll_to_bottom()

    def _on_stream_completed(self) -> None:
        if self._discard_stream_on_complete:
            self._discard_stream_bubble()
        else:
            self._mark_stream_finished(error=self._stream_finish_error)
            if self._stream_key is not None:
                self._completed_stream_keys.add(self._stream_key)
        self._stream_finish_error = False
        self._discard_stream_on_complete = False

    def _discard_stream_bubble(self) -> None:
        wrap = self._stream_wrap
        self._stream_screenshots = None
        self._stream_bubble = None
        self._stream_wrap = None
        if wrap is not None:
            self._messages_layout.removeWidget(wrap)
            wrap.hide()
            wrap.deleteLater()
        self._scroll_to_bottom()

    def _mark_stream_finished(self, *, error: bool = False) -> None:
        bubble = self._stream_bubble
        screenshots, self._stream_screenshots = self._stream_screenshots, None
        if bubble is not None:
            bubble.finish_streaming()
            if screenshots is not None and not error:
                bubble.add_screenshots(*screenshots)
            bubble.setProperty("streaming", False)
            bubble.setProperty("error", error)
            bubble.style().unpolish(bubble)
            bubble.style().polish(bubble)
        self._stream_bubble = None
        self._stream_wrap = None
        self._scroll_to_bottom()

    def _scroll_to_bottom(self) -> None:
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _request_context_compaction(self, remaining: str = "") -> None:
        french = i18n.get_language() == "fr"
        if self._busy:
            self.show_notice(
                "Un tour est déjà en cours dans cette discussion."
                if french else self._BUSY_TEXT
            )
            return
        if remaining.strip() or self._pending_attachments or not self._directives.is_empty:
            self.show_notice(
                "Utilise /compact seul, sans texte ni pièce jointe."
                if french else "Use /compact on its own, without text or attachments."
            )
            self._slash_palette.close_palette()
            return
        self._input.clear()
        self.context_compaction_requested.emit()

    def _on_send(self) -> None:
        if self._input.toPlainText().strip().casefold() == "/compact":
            self._request_context_compaction()
            return
        local = {
            "/status": {"id": "status.info", "handler_contract": "show_safe_status_v1"},
            "/help": {"id": "help.info", "handler_contract": "show_available_help_v1"},
            "/control": {"id": "control.toggle", "handler_contract": "toggle_conversation_control_v1"},
        }.get(self._input.toPlainText().strip().casefold())
        if local is not None:
            self._on_slash_selection(local)
            return
        waiting = bool(
            self._busy and self._tool_status in self._TOOL_WAITING_STATUSES
        )
        if self._busy and not waiting:
            self.show_notice(self._BUSY_TEXT)
            return
        if not waiting and self._slash_palette.activate_current():
            return
        text = escaped_literal_text(self._input.toPlainText()).strip()
        if waiting and (not text or len(text) > 160):
            self.show_notice(i18n.t("chat.tool_command_limit"))
            self._sync_send_state()
            return
        if not text and not self._pending_attachments:
            self._sync_send_state()
            return
        if waiting:
            # A waiting-turn command is text-only.  Preserve any draft files
            # for the next normal turn, but never attach them to lifecycle
            # controls such as status/resume/cancel.
            self._input.clear()
            self.send_text.emit(text)
            return
        if not self._directives.is_empty:
            try:
                self._directives.require_sendable(
                    body=text,
                    has_attachment=bool(self._pending_attachments),
                )
                self._directives._validate_bounds()
            except SlashDirectiveError as error:
                self.show_notice(error.message(i18n.get_language()))
                return
            for item in self._pending_attachments:
                item.validation_state = "pending"
                item.error_code = None
            self._rebuild_attachment_chips()
            self.submit_directive_draft.emit(
                text,
                list(self._pending_attachments),
                self._directives.to_wire(),
            )
            self._sync_send_state()
            return
        if self._pending_attachments:
            for item in self._pending_attachments:
                item.validation_state = "pending"
                item.error_code = None
            self._rebuild_attachment_chips()
            self.submit_draft.emit(text, list(self._pending_attachments))
            self._sync_send_state()
            return
        self._input.clear()
        self.send_text.emit(text)

    def _on_pick_file(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, i18n.t("chat.attach_file")
        )
        if not paths:
            self._input.setFocus()
            return
        next_order = 0
        if self._pending_attachments:
            next_order = max(
                item.logical_order for item in self._pending_attachments
            ) + 1
        for path in paths:
            try:
                attachment = stage_attachment(path, next_order)
            except DesktopAttachmentError as error:
                self.show_notice(
                    self._attachment_error_text(error), duration_ms=7000,
                )
                continue
            self._pending_attachments.append(attachment)
            next_order += 1
        self._rebuild_attachment_chips()
        self._sync_send_state()
        self._input.setFocus()


# ── Conversations panel ────────────────────────────────────────────────────

class _ConversationTitle(QLabel):
    """Fade only the overflowing edge of a single-line title."""

    def paintEvent(self, event) -> None:
        rect = self.contentsRect()
        if self.fontMetrics().horizontalAdvance(self.text()) <= rect.width():
            super().paintEvent(event)
            return
        right = rect.right() + 1
        fade_width = min(28, max(1, rect.width() // 3))
        fade = QLinearGradient(right - fade_width, 0, right, 0)
        ink = self.palette().color(self.foregroundRole())
        fade.setColorAt(0, ink)
        ink.setAlpha(0)
        fade.setColorAt(1, ink)
        painter = QPainter(self)
        painter.setClipRect(rect)
        painter.setPen(QPen(QBrush(fade), 1))
        painter.drawText(
            rect,
            self.alignment().value | Qt.TextFlag.TextSingleLine.value,
            self.text(),
        )
        painter.end()


class _ConversationAction(QPushButton):
    """Paint consistent, centered icons across desktop font stacks."""

    def __init__(self, kind: str, object_name: str, label: str):
        super().__init__()
        self._kind = kind
        self.setObjectName(object_name)
        self.setFixedSize(34, 34)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.width() / 2 - 10, self.height() / 2 - 10)
        color = self.palette().color(self.foregroundRole())
        if self._kind == "more":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            for y in (4.5, 10.0, 15.5):
                painter.drawEllipse(QPointF(10, y), 1.55, 1.55)
            painter.end()
            return

        path = QPainterPath()
        if self._kind == "rename":
            path.moveTo(3, 13)
            path.lineTo(13.5, 2.5)
            path.lineTo(17.5, 6.5)
            path.lineTo(7, 17)
            path.lineTo(2, 18)
            path.closeSubpath()
            path.moveTo(11.5, 4.5)
            path.lineTo(15.5, 8.5)
        elif self._kind == "move":
            path.moveTo(4, 3)
            path.lineTo(4, 10)
            path.quadTo(4, 13, 7, 13)
            path.lineTo(16, 13)
            path.moveTo(12, 9)
            path.lineTo(16, 13)
            path.lineTo(12, 17)
        else:
            path.moveTo(5, 5)
            path.lineTo(15, 15)
            path.moveTo(15, 5)
            path.lineTo(5, 15)
        pen = QPen(color, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(path)
        painter.end()


class _ConvRow(_PointerStyledButton):
    """One row in the conversations list."""

    open_clicked = Signal(str)
    rename_clicked = Signal(str, str)   # (conv_id, new_title)
    delete_clicked = Signal(str)
    move_clicked = Signal(str, object)

    def __init__(
        self,
        conv: dict,
        is_active: bool = False,
        *,
        folders: list[dict] | None = None,
        indented: bool = False,
        clock_12h: bool | None = None,
    ):
        super().__init__()
        self.setObjectName("convRow")
        self.setProperty("active", is_active)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._conv_id = conv.get("id", "")
        self._folder_id = conv.get("folder_id")
        self._folders = list(folders or [])

        row = QHBoxLayout(self)
        row.setContentsMargins(24 if indented else 12, 8, 9, 8)
        row.setSpacing(12)
        summary = QVBoxLayout()
        summary.setSpacing(3)

        self._full_title = conv.get("title") or i18n.t("conversations.new_conversation")
        self.setAccessibleName(self._full_title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: self.open_clicked.emit(self._conv_id))
        title = _ConversationTitle(self._full_title)
        title.setObjectName("convTitle")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(False)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        # Width is ignored so the title can shrink beside the actions.
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setToolTip(f"<qt>{html.escape(self._full_title)}</qt>")
        count = i18n.t("conversations.msg_count", count=conv.get("message_count", 0))
        updated_at = _format_time(conv.get("updated_at"), clock_12h=clock_12h)
        self._metadata = f"{count} · {updated_at}" if updated_at else count
        self._subtitle_label = QLabel(self._metadata)
        self._subtitle_label.setTextFormat(Qt.TextFormat.PlainText)
        self._subtitle_label.setObjectName("convSub")
        self._subtitle_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred,
        )
        self._subtitle_label.setToolTip(self._metadata)
        self.setAccessibleDescription(self._metadata)
        rename_btn = _ConversationAction(
            "rename", "convRename", i18n.t("conversations.rename"),
        )
        rename_btn.clicked.connect(self._prompt_rename)

        move_btn = _ConversationAction(
            "move", "convMove", i18n.t("conversations.move_to_folder"),
        )
        move_btn.clicked.connect(self._show_move_menu)

        del_btn = _ConversationAction(
            "delete", "convActionDel", i18n.t("conversations.delete"),
        )
        del_btn.clicked.connect(lambda: self.delete_clicked.emit(self._conv_id))

        summary.addWidget(title)
        summary.addWidget(self._subtitle_label)
        row.addLayout(summary, 1)
        row.setAlignment(summary, Qt.AlignmentFlag.AlignVCenter)
        actions = QHBoxLayout()
        actions.setSpacing(7)
        actions.addWidget(move_btn)
        actions.addWidget(rename_btn)
        actions.addWidget(del_btn)
        row.addLayout(actions)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt method name)
        layout = self.layout()
        return layout.sizeHint() if layout is not None else super().sizeHint()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def _show_move_menu(self) -> None:
        menu = QMenu(self)
        ungrouped = menu.addAction(
            i18n.t("conversations.remove_from_project")
        )
        ungrouped.setCheckable(True)
        ungrouped.setChecked(not self._folder_id)
        ungrouped.triggered.connect(
            lambda _checked=False: self.move_clicked.emit(self._conv_id, None)
        )
        if self._folders:
            menu.addSeparator()
        for folder in self._folders:
            folder_id = str(folder.get("id") or "")
            action = menu.addAction(str(folder.get("name") or ""))
            action.setCheckable(True)
            action.setChecked(folder_id == self._folder_id)
            action.triggered.connect(
                lambda _checked=False, fid=folder_id: self.move_clicked.emit(
                    self._conv_id, fid,
                )
            )
        menu.exec(self.mapToGlobal(self.rect().bottomRight()))

    def _prompt_rename(self) -> None:
        # Prompt for a new title, pre-filled with the current one. Emit only on
        # accept with a non-empty trimmed value; the store layer trims + caps
        # again, so this is just an early UX guard against blank renames.
        new_title, ok = QInputDialog.getText(
            self,
            i18n.t("conversations.rename_title"),
            i18n.t("conversations.rename_prompt"),
            text=self._full_title,
        )
        if not ok:
            return
        new_title = new_title.strip()
        if not new_title:
            return
        self.rename_clicked.emit(self._conv_id, new_title)

    def resizeEvent(self, event):
        label = self._subtitle_label
        label.setText(
            label.fontMetrics().elidedText(
                self._metadata, Qt.TextElideMode.ElideRight, label.contentsRect().width(),
            )
        )
        super().resizeEvent(event)


class _FolderIcon(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(18, 18)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = get_theme_manager().palette
        pen = QPen(palette.color("text", 215), 1.25)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(palette.color("primary", 32))
        path = QPainterPath()
        path.moveTo(2, 6)
        path.quadTo(2, 4, 4, 4)
        path.lineTo(7, 4)
        path.lineTo(9, 6)
        path.lineTo(14, 6)
        path.quadTo(16, 6, 16, 8)
        path.lineTo(16, 12.5)
        path.quadTo(16, 14.5, 14, 14.5)
        path.lineTo(4, 14.5)
        path.quadTo(2, 14.5, 2, 12.5)
        path.closeSubpath()
        painter.drawPath(path)
        painter.end()


class _FolderRow(_PointerStyledButton):
    """Visually distinct canonical folder header and its compact settings."""

    collapsed_changed = Signal(str, bool)
    new_conversation_clicked = Signal(str)
    rename_clicked = Signal(str, str)
    context_policy_changed = Signal(str, bool)
    reorder_clicked = Signal(str, int)
    delete_clicked = Signal(str, int, object)

    def __init__(self, folder: dict, count: int, index: int, total: int):
        super().__init__()
        self.setObjectName("folderRow")
        self._folder = dict(folder)
        self._folder_id = str(folder.get("id") or "")
        self._folder_name = str(folder.get("name") or "")
        self._collapsed = bool(folder.get("collapsed", False))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(self._folder_name)
        self.setCheckable(True)
        self.setChecked(not self._collapsed)
        self.clicked.connect(self._request_toggle)

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 8, 8)
        row.setSpacing(7)
        icon = _FolderIcon()
        title = _ConversationTitle(self._folder_name)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setObjectName("folderTitle")
        title.setToolTip(f"<qt>{html.escape(self._folder_name)}</qt>")
        title.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred,
        )
        count_label = QLabel(str(count))
        count_label.setObjectName("folderCount")
        self._count_label = count_label
        settings = _ConversationAction(
            "more", "folderMenu", i18n.t("conversations.folder_settings"),
        )
        settings.setFixedSize(28, 26)
        settings.clicked.connect(
            lambda: self._show_settings(settings, index, total)
        )
        for decoration in (icon, title, count_label):
            decoration.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(icon)
        row.addWidget(title, 1)
        row.addWidget(count_label)
        row.addWidget(settings)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt method name)
        return self.layout().sizeHint()

    def _request_toggle(self) -> None:
        # The PC snapshot confirms expansion; a failed mutation must not leave
        # the accessible checked state ahead of the actual project contents.
        self.setChecked(not self._collapsed)
        self.collapsed_changed.emit(self._folder_id, not self._collapsed)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def set_member_count(self, count: int) -> None:
        self._count_label.setText(str(count))

    def _show_settings(self, anchor: QWidget, index: int, total: int) -> None:
        menu = QMenu(self)
        new_chat = menu.addAction(i18n.t("conversations.new_chat"))
        new_chat.triggered.connect(
            lambda: self.new_conversation_clicked.emit(self._folder_id)
        )
        rename = menu.addAction(i18n.t("conversations.rename_folder"))
        rename.triggered.connect(self._prompt_rename)
        settings_menu = menu.addMenu(i18n.t("conversations.folder_settings"))
        allow = settings_menu.addAction(
            i18n.t("conversations.allow_folder_context")
        )
        allow.setCheckable(True)
        allow.setChecked(bool(self._folder.get("allow_folder_context", False)))
        allow.triggered.connect(
            lambda checked: self.context_policy_changed.emit(
                self._folder_id, bool(checked),
            )
        )
        menu.addSeparator()
        move_up = menu.addAction(i18n.t("conversations.move_folder_up"))
        move_up.setEnabled(index > 0)
        move_up.triggered.connect(
            lambda: self.reorder_clicked.emit(self._folder_id, -1)
        )
        move_down = menu.addAction(i18n.t("conversations.move_folder_down"))
        move_down.setEnabled(index + 1 < total)
        move_down.triggered.connect(
            lambda: self.reorder_clicked.emit(self._folder_id, 1)
        )
        menu.addSeparator()
        delete = menu.addAction(i18n.t("conversations.delete_project"))
        delete.triggered.connect(self._confirm_delete)
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomRight()))

    def _confirm_delete(self) -> None:
        snapshot = conversations.conversation_snapshot()
        if snapshot.get("snapshot_error"):
            return
        folder = next(
            (
                item
                for item in snapshot.get("folders") or []
                if str(item.get("id") or "") == self._folder_id
            ),
            None,
        )
        if folder is None:
            return
        member_ids = [
            item["id"]
            for item in snapshot.get("items") or []
            if item.get("folder_id") == self._folder_id
        ]
        count = len(member_ids)
        confirm_key = (
            "conversations.delete_project_confirm_one"
            if count == 1
            else "conversations.delete_project_confirm"
        )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(i18n.t("conversations.delete_project"))
        box.setText(i18n.t(
            confirm_key,
            name=str(folder.get("name") or self._folder_name),
            count=count,
        ))
        delete_button = box.addButton(
            i18n.t("deletion.confirm.allow"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        cancel_button = box.addButton(
            i18n.t("deletion.confirm.cancel"),
            QMessageBox.ButtonRole.RejectRole,
        )
        box.setDefaultButton(cancel_button)
        box.exec()
        if box.clickedButton() is delete_button:
            self.delete_clicked.emit(self._folder_id, count, member_ids)

    def _prompt_rename(self) -> None:
        name, accepted = QInputDialog.getText(
            self,
            i18n.t("conversations.rename_folder"),
            i18n.t("conversations.folder_name"),
            text=self._folder_name,
        )
        name = name.strip()
        if accepted and name and name != self._folder_name:
            self.rename_clicked.emit(self._folder_id, name)


class _FolderContents(QWidget):
    """Reveal project conversations without changing the popup geometry."""

    def __init__(self, collapsed: bool, parent: QWidget):
        super().__init__(parent)
        self._collapsed = collapsed
        self.setMinimumHeight(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._rows_host = QWidget(self)
        self._rows_layout = QVBoxLayout(self._rows_host)
        self._rows_layout.setContentsMargins(0, 6, 0, 0)
        self._rows_layout.setSpacing(6)
        clip = QVBoxLayout(self)
        clip.setContentsMargins(0, 0, 0, 0)
        clip.setSpacing(0)
        clip.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        clip.addWidget(self._rows_host, 0, Qt.AlignmentFlag.AlignTop)
        self._animation = QPropertyAnimation(self, b"maximumHeight", self)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.finished.connect(self._finish_animation)

        self._fill_timer = QTimer(self)
        self._fill_timer.setInterval(10)
        self._fill_timer.timeout.connect(self._fill_batch)
        self._remaining = ()
        self._next_row = 0
        self._append_row = None
        self._placeholder = None

    def populate(self, members, append_row):
        # Paint the first viewport before constructing off-screen controls.
        self._remaining, self._append_row = members, append_row
        self._next_row = 0
        self._fill_batch()

    def _fill_batch(self):
        if self._append_row is None:
            return
        if self._placeholder is not None:
            self._rows_layout.removeItem(self._placeholder)
        end = min(self._next_row + 16, len(self._remaining))
        for idx in range(self._next_row, end):
            self._append_row(self._remaining[idx])
        self._next_row = end
        left = len(self._remaining) - end
        if left and self._rows_layout.count():
            first = self._rows_layout.itemAt(0).widget()
            spacing = self._rows_layout.spacing()
            height = left * (first.sizeHint().height() + spacing) - spacing
            self._rows_layout.addSpacing(max(0, height))
            self._placeholder = self._rows_layout.itemAt(self._rows_layout.count() - 1)
        else:
            self._placeholder = None
        if left and not self._collapsed:
            self._fill_timer.start()
        elif not left:
            self.cancel_fill()

    def cancel_fill(self):
        self._fill_timer.stop()
        self._remaining, self._append_row = (), None

    def reveal_from(self, height: int | None) -> None:
        if self._rows_layout.isEmpty():
            self.hide()
            return
        content_height = self._rows_layout.sizeHint().height()
        end = 0 if self._collapsed else content_height
        self.setEnabled(not self._collapsed)
        if height is None or not self.isVisible() or reduced_motion_requested(self):
            self._finish_animation()
            return
        # Clip the full-size rows instead of squeezing their text and buttons.
        self._rows_host.setFixedHeight(content_height)
        height = max(0, min(height, content_height))
        self._animation.stop()
        if height == end:
            self._finish_animation()
            return
        self.setMaximumHeight(height)
        self._animation.setCurrentTime(0)
        duration = MOTION.collapse_ms if self._collapsed else MOTION.navigation_ms
        # A quick reversal travels only the remaining distance, without a new
        # slow start or a queue of animations after repeated project clicks.
        distance = abs(end - height) / max(1, content_height)
        self._animation.setDuration(max(MOTION.micro_ms, round(duration * distance)))
        self._animation.setStartValue(height)
        self._animation.setEndValue(end)
        self._animation.start()

    def _finish_animation(self) -> None:
        if self._collapsed:
            self.hide()
        else:
            self._rows_host.setMinimumHeight(0)
            self._rows_host.setMaximumHeight(16777215)
            self.setMaximumHeight(16777215)

    def hideEvent(self, event) -> None:
        self._fill_timer.stop()
        self._animation.stop()
        self._finish_animation()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._collapsed and self._append_row is not None:
            self._fill_timer.start()


class _ConversationsPanel(QWidget):
    """List of past conversations + 'new chat' action."""

    new_conversation = Signal()
    open_conversation = Signal(str)
    rename_conversation = Signal(str, str)
    delete_conversation = Signal(str)
    folder_mutation_requested = Signal(dict)
    snapshot_ready = Signal(object)
    bulk_delete_ungrouped_requested = Signal(int, object)

    def __init__(self):
        super().__init__()
        self._active_id: str | None = None
        self._rendered_active_id: str | None = None
        self._last_signature = None
        self._rendered_projection = None
        self._last_snapshot: dict | None = None
        self._row_widgets: dict[str, _ConvRow] = {}
        self._ungrouped: dict[str, dict] = {}
        self._pending_pages: dict[QWidget, list[str]] = {}
        self._folder_widgets: dict[str, _FolderRow] = {}
        self._folder_contents: dict[str, _FolderContents] = {}
        self._folder_members: dict[str, list[dict]] = {}
        self._pending_toggles: dict[str, tuple[str, bool]] = {}
        self._poll_in_flight = False
        self.snapshot_ready.connect(self._accept_polled_snapshot)
        self._empty_label: QLabel | None = None
        self._optimistic_hidden_ids: set[str] = set()
        self._optimistic_restore_items: dict[str, dict] = {}
        self._optimistic_restore_order: dict[str, int] = {}
        self._motion = MotionController(
            self,
            reduced_motion=lambda: reduced_motion_requested(self),
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        header = QHBoxLayout()
        self._title = QLabel(i18n.t("conversations.title"))
        self._title.setObjectName("panelTitle")
        self._new_btn = QPushButton("＋ " + i18n.t("conversations.new_chat"))
        self._new_btn.setObjectName("primaryBtn")
        self._new_btn.setProperty("conversationNew", True)
        self._new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._new_btn.clicked.connect(self.new_conversation.emit)
        self._more_btn = _ConversationAction(
            "more", "convMore", i18n.t("conversations.more_actions"),
        )
        self._more_btn.setFixedSize(30, 30)
        self._more_btn.clicked.connect(self._show_more_menu)
        header.addWidget(self._title)
        header.addStretch()
        header.addWidget(self._new_btn)
        header.addWidget(self._more_btn)
        outer.addLayout(header)

        self._delete_notice = QLabel(self)
        self._delete_notice.setObjectName("chatNotice")
        self._delete_notice.setWordWrap(True)
        self._delete_notice.hide()
        outer.addWidget(self._delete_notice)
        self._delete_notice_timer = QTimer(self)
        self._delete_notice_timer.setSingleShot(True)
        self._delete_notice_timer.timeout.connect(self._delete_notice.hide)
        self._history_notice = QLabel(self)
        self._history_notice.setObjectName("chatNotice")
        self._history_notice.setWordWrap(True)
        self._history_notice.hide()
        outer.addWidget(self._history_notice)
        self._snapshot_error = ""

        scroll = self._scroll = QScrollArea()
        scroll.setObjectName("conversationScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )

        self._host = QWidget()
        # QScrollArea.setWidget() forces autoFillBackground(True) on the host,
        # which paints the default grey palette. Name it so the stylesheet can
        # force it back to transparent and keep the app's dark background.
        self._host.setObjectName("panelHost")
        self._host_layout = QVBoxLayout(self._host)
        self._host_layout.setContentsMargins(0, 0, 6, 0)
        self._host_layout.setSpacing(6)
        self._host_layout.addStretch(1)
        scroll.setWidget(self._host)
        outer.addWidget(scroll, 1)
        self._scroll_value_to_restore: int | None = None
        self._folder_focus_to_restore: str | None = None
        self._scroll_restore_timer = QTimer(self)
        self._scroll_restore_timer.setSingleShot(True)
        self._scroll_restore_timer.timeout.connect(self._restore_scroll)
        self._page_fill = QTimer(self)
        self._page_fill.setSingleShot(True)
        self._page_fill.timeout.connect(self._fill_visible_pages)
        scroll.verticalScrollBar().valueChanged.connect(self._schedule_page_fill)
        scroll.verticalScrollBar().rangeChanged.connect(self._schedule_page_fill)

        # Re-translate the header + rebuild rows (so per-row labels re-translate)
        # on language change.
        i18n.add_listener(self._retranslate)
        self.destroyed.connect(lambda: i18n.remove_listener(self._retranslate))
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(750)
        self._poll_timer.timeout.connect(self.request_snapshot)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._poll_timer.start()
        self._schedule_page_fill()

    def hideEvent(self, event) -> None:
        self._poll_timer.stop()
        self._page_fill.stop()
        super().hideEvent(event)

    def _retranslate(self) -> None:
        self._title.setText(i18n.t("conversations.title"))
        self._new_btn.setText("＋ " + i18n.t("conversations.new_chat"))
        more_label = i18n.t("conversations.more_actions")
        self._more_btn.setToolTip(more_label)
        self._more_btn.setAccessibleName(more_label)
        # A change in the presentation does not require another disk scan.
        self._rendered_projection = None
        if self._last_snapshot is not None:
            self.refresh(snapshot=self._last_snapshot)

    def show_notice(self, message: str) -> None:
        self._delete_notice.setText(message)
        self._delete_notice.show()
        self._delete_notice_timer.start(5000)

    def set_active(self, conv_id: str | None) -> None:
        if conv_id == self._active_id and self._last_snapshot is not None:
            return
        self._active_id = conv_id
        if self._last_snapshot is None:
            # An explicit selection on an already visible, unpopulated panel
            # needs its active row immediately. Startup and navigation keep
            # their deferred path and never duplicate an in-flight read.
            if conv_id and self.isVisible() and not self._poll_in_flight:
                self.refresh()
            else:
                self.request_snapshot()
            return
        # Selection only changes the previous and next rows. Looking through
        # every constructed row here makes conversation switching scale with
        # the entire history even though the rest of the panel is unchanged.
        for row_id, active in (
            (self._rendered_active_id, False),
            (conv_id, True),
        ):
            if row_id is None:
                continue
            row = self._row_widgets.get(row_id)
            if row is None:
                continue
            if bool(row.property("active")) == active:
                continue
            row.setProperty("active", active)
            row.style().unpolish(row)
            row.style().polish(row)
            if active:
                self._motion.fade_in(row, MOTION.state_ms)
        self._rendered_active_id = conv_id

    def set_optimistic_hidden(
        self, conv_ids, hidden: bool, *, snapshot: dict | None = None,
        revision: int = 0,
    ) -> None:
        ids = {str(conv_id or "") for conv_id in conv_ids if str(conv_id or "")}
        if hidden:
            self._optimistic_hidden_ids.update(ids)
            for conv_id in ids:
                self._optimistic_restore_items.pop(conv_id, None)
                self._optimistic_restore_order.pop(conv_id, None)
                self._ungrouped.pop(conv_id, None)
                row = self._row_widgets.pop(conv_id, None)
                if row is not None:
                    row.setEnabled(False)
                    row.hide()
                    row.parentWidget().layout().removeWidget(row)
                    row.deleteLater()
            if not self._ungrouped:
                for page in self._pending_pages:
                    self._host_layout.removeWidget(page)
                    page.hide()
                    page.deleteLater()
                self._pending_pages.clear()
                if not (self._last_snapshot or {}).get("folders"):
                    self._show_empty_label()
            self._schedule_page_fill()
            self._update_folder_counts()
        else:
            self._optimistic_hidden_ids.difference_update(ids)
            if isinstance(snapshot, dict):
                for index, item in enumerate(snapshot.get("items") or []):
                    conv_id = str(item.get("id") or "")
                    if conv_id in ids:
                        self._optimistic_restore_items[conv_id] = dict(item)
                        self._optimistic_restore_order[conv_id] = index
            for conv_id in ids:
                if not isinstance(snapshot, dict):
                    self._optimistic_restore_items.pop(conv_id, None)
                    self._optimistic_restore_order.pop(conv_id, None)
            if snapshot is None and self._last_snapshot is not None:
                self._last_snapshot["items"] = [
                    item for item in self._last_snapshot["items"]
                    if str(item.get("id") or "") not in ids
                ]
                self._last_snapshot["snapshot_revision"] = max(
                    int(self._last_snapshot.get("snapshot_revision") or 0),
                    int(revision or 0),
                )
                self._last_signature = self._snapshot_signature(self._last_snapshot)
                self._update_folder_counts()
        if isinstance(snapshot, dict):
            self.refresh(snapshot=snapshot)

    def _update_folder_counts(self) -> None:
        counts = {folder_id: 0 for folder_id in self._folder_widgets}
        for item in (self._last_snapshot or {}).get("items") or []:
            conv_id = str(item.get("id") or "")
            folder_id = str(item.get("folder_id") or "")
            if folder_id in counts and conv_id not in self._optimistic_hidden_ids:
                counts[folder_id] += 1
        for folder_id, count in counts.items():
            self._folder_widgets[folder_id].set_member_count(count)

    def _show_empty_label(self) -> None:
        if self._empty_label is not None:
            return
        label = QLabel(i18n.t("conversations.empty"), self._host)
        label.setObjectName("panelEmpty")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._host_layout.insertStretch(0, 1)
        self._host_layout.insertWidget(1, label)
        self._empty_label = label

    @staticmethod
    def _snapshot_signature(snapshot: dict):
        return (
            int(snapshot.get("snapshot_revision") or 0),
            tuple(
                (
                    folder.get("id"), folder.get("name"), folder.get("order"),
                    bool(folder.get("collapsed", False)),
                    bool(folder.get("allow_folder_context", False)),
                )
                for folder in snapshot.get("folders") or []
            ),
            tuple(
                (
                    item.get("id"), item.get("title"), item.get("updated_at"),
                    item.get("folder_id"), item.get("message_count"),
                )
                for item in snapshot.get("items") or []
            ),
        )

    def _poll_canonical_store(self) -> None:
        if not self.isVisible():
            return
        self._accept_polled_snapshot(conversations.conversation_snapshot())

    def request_snapshot(self, *, opening=False) -> None:
        if self._poll_in_flight or not (opening or self.isVisible()):
            return
        self._poll_in_flight = True
        if self._last_snapshot is None and self._empty_label is None:
            self._show_empty_label()
            self._empty_label.setText(i18n.t("conversations.loading"))
            self._more_btn.setEnabled(False)

        def read():
            snapshot = None
            try:
                snapshot = conversations.conversation_snapshot()
            except (OSError, ValueError):
                pass
            finally:
                try:
                    self.snapshot_ready.emit(snapshot)
                except RuntimeError:
                    pass  # Panel closed while the canonical store was being read.
        QThreadPool.globalInstance().start(read)

    def _accept_polled_snapshot(self, snapshot) -> None:
        self._poll_in_flight = False
        if not self.isVisible():
            return
        if snapshot is None or snapshot.get("snapshot_error"):
            self.refresh(snapshot=snapshot or conversations.unavailable_conversation_snapshot())
            return
        if int(snapshot.get("snapshot_revision") or 0) < int(
            (self._last_snapshot or {}).get("snapshot_revision") or 0
        ):
            return
        if (self._snapshot_error or self._snapshot_signature(snapshot) != self._last_signature
                or getattr(self, "_row_clock_12h", None) != timefmt.use_12h()):
            self.refresh(snapshot=snapshot)

    def conversation_snapshot(self) -> dict:
        snapshot = self._last_snapshot or {}
        return {
            "items": [dict(item) for item in snapshot.get("items") or []],
            "folders": [dict(item) for item in snapshot.get("folders") or []],
            "snapshot_revision": snapshot.get("snapshot_revision", 0),
        }

    def visible_conversation_ids(self) -> list[str]:
        # Deletion fallback uses the full displayed order, including offscreen
        # conversations for which no Qt controls have been constructed yet.
        return [
            key for key in self._row_widgets if key not in self._ungrouped
        ] + list(self._ungrouped)

    def _show_more_menu(self) -> None:
        menu = QMenu(self)
        create = menu.addAction(i18n.t("conversations.create_folder"))
        create.triggered.connect(self._prompt_create_folder)
        delete_all = menu.addAction(
            i18n.t("conversations.delete_all_ungrouped")
        )
        delete_all.triggered.connect(self._confirm_bulk_delete)
        menu.exec(self._more_btn.mapToGlobal(self._more_btn.rect().bottomRight()))

    def _prompt_create_folder(self) -> None:
        name, accepted = QInputDialog.getText(
            self,
            i18n.t("conversations.create_folder"),
            i18n.t("conversations.folder_name"),
        )
        name = name.strip()
        if accepted and name:
            self.folder_mutation_requested.emit({
                "action": "create",
                "name": name,
            })

    def _confirm_bulk_delete(self) -> None:
        if self._snapshot_error:
            return
        snapshot = self.conversation_snapshot()
        targets = [
            item["id"] for item in snapshot.get("items") or []
            if not item.get("folder_id")
        ]
        affected = len(targets)
        if affected <= 0:
            QMessageBox.information(
                self,
                i18n.t("conversations.delete_all_ungrouped"),
                i18n.t("conversations.bulk_delete_none"),
            )
            return
        phrase = f"DELETE {affected}"
        typed, accepted = QInputDialog.getText(
            self,
            i18n.t("conversations.bulk_delete_title"),
            i18n.t(
                "conversations.bulk_delete_confirm",
                count=affected,
                phrase=phrase,
            ),
        )
        if accepted and typed.strip() == phrase:
            self.bulk_delete_ungrouped_requested.emit(affected, targets)

    def _emit_folder_state(self, folder_id: str, collapsed: bool) -> None:
        self.folder_mutation_requested.emit({
            "action": "collapse",
            "folder_id": folder_id,
            "collapsed": collapsed,
        })
        if folder_id not in self._pending_toggles:
            self._poll_canonical_store()

    def preview_folder_toggle(self, folder_id: str, collapsed: bool, operation_id: str) -> None:
        self._pending_toggles[folder_id] = (operation_id, collapsed)
        if folder_id in self._folder_widgets:
            self._set_folder_visibility(folder_id, collapsed)

    def finish_folder_toggle(self, folder_id: str, operation_id: str, snapshot) -> None:
        pending = self._pending_toggles.get(folder_id)
        if pending and pending[0] == operation_id:
            self._pending_toggles.pop(folder_id)
        if snapshot is not None or self._last_snapshot is not None:
            self.refresh(snapshot=snapshot or self._last_snapshot)
        if snapshot is None:
            self.request_snapshot()

    def _make_conversation(self, conv, folders, *, indented):
        row = _ConvRow(conv, is_active=conv.get("id") == self._active_id, folders=folders,
                       indented=indented, clock_12h=self._row_clock_12h)
        row.open_clicked.connect(self.open_conversation.emit)
        row.rename_clicked.connect(self.rename_conversation.emit)
        row.delete_clicked.connect(self.delete_conversation.emit)
        row.move_clicked.connect(self._emit_move)
        return row

    def _set_folder_visibility(self, folder_id, collapsed):
        header = self._folder_widgets[folder_id]
        if header._collapsed == collapsed:
            return
        contents = self._folder_contents[folder_id]
        start = 0 if contents.isHidden() else contents.height()
        header._collapsed = contents._collapsed = collapsed
        header.setChecked(not collapsed)
        members = self._folder_members.get(folder_id, ())
        if not collapsed and contents._rows_layout.isEmpty():
            def append_row(conv):
                if conv["id"] not in self._optimistic_hidden_ids:
                    row = self._make_conversation(conv, self._last_snapshot["folders"], indented=True)
                    contents._rows_layout.addWidget(row)
                    row.show()
                    self._row_widgets[row._conv_id] = row
            contents.populate(members, append_row)
        if collapsed:
            contents._fill_timer.stop()
        elif contents._append_row is not None:
            contents._fill_timer.start()
        for index in range(contents._rows_layout.count()):
            row = contents._rows_layout.itemAt(index).widget()
            if row is None:
                continue
            if collapsed:
                self._row_widgets.pop(row._conv_id, None)
            elif row._conv_id not in self._optimistic_hidden_ids:
                row.show()
                self._row_widgets[row._conv_id] = row
                active = row._conv_id == self._active_id
                if row.property("active") != active:
                    row.setProperty("active", active)
                    row.style().unpolish(row)
                    row.style().polish(row)
            else:
                row.hide()
        contents.show()
        contents._rows_layout.activate()
        contents._rows_host.updateGeometry()
        contents.layout().activate()
        contents.parentWidget().layout().invalidate()
        contents.reveal_from(start)

    def _emit_new_in_folder(self, folder_id: str) -> None:
        self.folder_mutation_requested.emit({
            "action": "new_conversation",
            "folder_id": folder_id,
        })

    def _emit_delete_folder(self, folder_id: str, expected_count: int, expected_ids: list) -> None:
        self.folder_mutation_requested.emit({
            "action": "delete",
            "folder_id": folder_id,
            "expected_count": expected_count,
            "expected_ids": expected_ids,
        })

    def _emit_folder_rename(self, folder_id: str, name: str) -> None:
        self.folder_mutation_requested.emit({
            "action": "rename",
            "folder_id": folder_id,
            "name": name,
        })

    def _emit_folder_context(self, folder_id: str, allow: bool) -> None:
        self.folder_mutation_requested.emit({
            "action": "context",
            "folder_id": folder_id,
            "allow": allow,
        })

    def _emit_folder_reorder(self, folder_id: str, delta: int) -> None:
        ids = [
            str(folder.get("id") or "")
            for folder in conversations.list_folders()
        ]
        try:
            index = ids.index(folder_id)
        except ValueError:
            return
        target = index + int(delta)
        if target < 0 or target >= len(ids):
            return
        ids[index], ids[target] = ids[target], ids[index]
        self.folder_mutation_requested.emit({
            "action": "reorder",
            "folder_ids": ids,
        })

    def _emit_move(self, conv_id: str, folder_id) -> None:
        self.folder_mutation_requested.emit({
            "action": "move",
            "conversation_id": conv_id,
            "folder_id": folder_id,
        })

    def _capture_scroll(self, snapshot: dict) -> None:
        self._scroll_restore_timer.stop()
        if not self.isVisible():
            self._scroll_value_to_restore = None
            self._folder_focus_to_restore = None
            return
        # Keep the original position if another snapshot arrives before the
        # scroll area has finished laying out the first one.
        if self._scroll_value_to_restore is None:
            self._scroll_value_to_restore = self._scroll.verticalScrollBar().value()
        focused = QApplication.focusWidget()
        if focused is None or not self._host.isAncestorOf(focused):
            return
        for folder in snapshot.get("folders") or []:
            folder_id = str(folder.get("id") or "")
            row = self._folder_widgets.get(folder_id)
            if row is focused:
                self._folder_focus_to_restore = folder_id
                break
        # Removing a focused row action sends Qt through the remaining
        # buttons, and QScrollArea follows them. Park focus before rebuilding.
        self._scroll.setFocus(Qt.FocusReason.OtherFocusReason)

    def _restore_scroll(self) -> None:
        scroll_value, self._scroll_value_to_restore = self._scroll_value_to_restore, None
        folder_id, self._folder_focus_to_restore = self._folder_focus_to_restore, None
        if scroll_value is None or not self.isVisible():
            return
        self._host_layout.activate()
        if folder_id is not None and self._scroll.hasFocus():
            row = self._folder_widgets.get(folder_id)
            if row is not None:
                row.setFocus(Qt.FocusReason.OtherFocusReason)
        self._scroll.verticalScrollBar().setValue(scroll_value)

    def _schedule_page_fill(self, *_args) -> None:
        if self._pending_pages and self.isVisible():
            self._page_fill.start(0)

    def _fill_history_page(self, page: QWidget) -> None:
        ids = self._pending_pages.pop(page)
        layout = page.layout()
        folders = (self._last_snapshot or {}).get("folders") or []
        for key in ids:
            item = self._ungrouped.get(key)
            if item is None:
                continue  # Hidden by an optimistic deletion since the read.
            row = self._make_conversation(item, folders, indented=False)
            self._row_widgets[key] = row
            layout.addWidget(row)
            row.show()
        page.setMinimumHeight(0)
        page.setMaximumHeight(16777215)
        page.setVisible(bool(layout.count()))

    def _fill_visible_pages(self) -> None:
        if not self.isVisible():
            return
        # A page is a lightweight spacer until it nears the viewport. A jump
        # to the end of a large profile skips all intervening controls.
        viewport = self._scroll.viewport()
        height = viewport.height()
        for page in list(self._pending_pages):
            y = page.mapTo(viewport, QPoint()).y()
            if y < 2 * height and y + page.height() > -height:
                self._fill_history_page(page)

    def _refresh_changed_summaries(self, snapshot, previous_items, current_items) -> bool:
        """Replace only changed rows if order and project membership are intact."""
        if previous_items == current_items:
            return True
        if len(previous_items) != len(current_items):
            return False
        changes = []
        for index, (old, new) in enumerate(zip(previous_items, current_items)):
            if old == new:
                continue
            row = self._row_widgets.get(new[0])
            if old[0] != new[0] or old[3] or new[3] or new[0] not in self._ungrouped:
                return False
            changes.append((index, row))
        scroll = self._scroll.verticalScrollBar()
        position = scroll.value()
        for index, old in changes:
            item = snapshot["items"][index]
            self._ungrouped[item["id"]] = dict(item)
            if old is None:
                continue
            row = self._make_conversation(item, snapshot.get("folders") or [], indented=False)
            focus = QApplication.focusWidget()
            focused = focus is old or (focus is not None and old.isAncestorOf(focus))
            old.parentWidget().layout().replaceWidget(
                old, row, Qt.FindChildOption.FindDirectChildrenOnly,
            )
            self._row_widgets[row._conv_id] = row
            row.show()
            if focused:
                replacement = row.findChild(QPushButton, focus.objectName()) if focus is not old else row
                (replacement or row).setFocus(Qt.FocusReason.OtherFocusReason)
            old.hide()
            old.deleteLater()
        scroll.setValue(position)
        return True

    def refresh(self, *, snapshot: dict | None = None) -> None:
        snapshot = snapshot or conversations.conversation_snapshot()
        self._snapshot_error = str(snapshot.get("snapshot_error") or "")
        self._more_btn.setEnabled(not self._snapshot_error)
        self._history_notice.setVisible(bool(self._snapshot_error))
        if self._snapshot_error:
            self._history_notice.setText(i18n.t("conversations.incomplete"))
            if self._last_snapshot is not None or not snapshot.get("items"):
                if self._last_snapshot is None and self._empty_label is not None:
                    self._empty_label.setText(i18n.t("conversations.load_failed"))
                return
        if (
            self._last_snapshot is not None
            and int(snapshot.get("snapshot_revision") or 0)
            < int(self._last_snapshot.get("snapshot_revision") or 0)
        ):
            snapshot = self._last_snapshot
        # Navigation and canonical polling often deliver the same projection.
        # Keep existing rows, focus, scroll and any running project animation
        # when nothing rendered has changed. Optimistic rollback and localized
        # timestamps participate too; a store revision alone is not sufficient.
        projection = (
            self._snapshot_signature(snapshot),
            frozenset(self._optimistic_hidden_ids),
            tuple(
                (key, self._snapshot_signature({"items": [item]}))
                for key, item in self._optimistic_restore_items.items()
            ),
            tuple(self._optimistic_restore_order.items()),
            i18n.get_language(), timefmt.use_12h(),
        )
        self._row_clock_12h = projection[-1]
        previous = self._rendered_projection
        signature = projection[0]
        # A project toggle or a changed summary need not replace unrelated rows.
        if (previous is not None and previous[1:] == projection[1:]
                and self._active_id == self._rendered_active_id
                and [(f[:3], f[4:]) for f in previous[0][1]] == [(f[:3], f[4:]) for f in signature[1]]
                and self._refresh_changed_summaries(snapshot, previous[0][2], signature[2])):
            self._last_snapshot = {
                "items": [dict(item) for item in snapshot.get("items") or []],
                "folders": [dict(item) for item in snapshot.get("folders") or []],
                "snapshot_revision": snapshot.get("snapshot_revision", 0),
            }
            for folder in self._last_snapshot["folders"]:
                fid = str(folder.get("id") or "")
                pending = self._pending_toggles.get(fid)
                self._set_folder_visibility(fid, pending[1] if pending else bool(folder.get("collapsed")))
            self._last_signature = signature
            self._rendered_projection = projection
            return
        animation_starts = {}
        for folder in snapshot.get("folders") or []:
            folder_id = str(folder.get("id") or "")
            row = self._folder_widgets.get(folder_id)
            contents = self._folder_contents.get(folder_id)
            if contents is not None and (
                row._collapsed != bool(folder.get("collapsed", False))
                or contents._animation.state() == QPropertyAnimation.State.Running
            ):
                animation_starts[folder_id] = (
                    0 if contents.isHidden() else contents.height()
                )
        for contents in self._folder_contents.values():
            contents._animation.stop()
            contents.cancel_fill()
        self._capture_scroll(snapshot)
        active_changed = self._active_id != self._rendered_active_id
        self._page_fill.stop()
        self._pending_pages.clear()
        self._ungrouped.clear()
        while self._host_layout.count() > 1:
            item = self._host_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self._row_widgets.clear()
        self._folder_widgets.clear()
        self._folder_contents.clear()
        self._empty_label = None
        self._last_snapshot = {
            "items": [dict(item) for item in snapshot.get("items") or []],
            "folders": [dict(item) for item in snapshot.get("folders") or []],
            "snapshot_revision": snapshot.get("snapshot_revision", 0),
        }
        self._last_signature = signature
        canonical_items = list(snapshot.get("items") or [])
        items = []
        visible_ids = set()
        for item in canonical_items:
            conv_id = str(item.get("id") or "")
            if conv_id not in self._optimistic_hidden_ids:
                items.append(item)
                visible_ids.add(conv_id)
        restore_items = []
        for conv_id, item in self._optimistic_restore_items.items():
            if conv_id not in visible_ids:
                restore_items.append((
                    self._optimistic_restore_order.get(conv_id, len(items)),
                    item,
                ))
        for index, item in sorted(restore_items, key=lambda pair: pair[0]):
            items.insert(min(max(index, 0), len(items)), item)
        folders = list(snapshot.get("folders") or [])
        members_by_folder: dict[str, list[dict]] = {}
        ungrouped = []
        for item in items:
            folder_id = item.get("folder_id")
            if not folder_id:
                ungrouped.append(item)
            elif isinstance(folder_id, str):
                members_by_folder.setdefault(folder_id, []).append(item)
        self._folder_members = members_by_folder
        if not items and not folders:
            # An empty list is a valid state — never auto-create here. A new
            # conversation is created only when the user clicks "New chat"
            # or sends a first message.
            self._show_empty_label()
            self._rendered_active_id = self._active_id
            self._scroll_value_to_restore = None
            self._folder_focus_to_restore = None
            self._rendered_projection = projection
            return
        insert_at = 0

        def register_conversation(row: _ConvRow) -> None:
            self._row_widgets[str(row._conv_id or "")] = row
            if active_changed and row.property("active"):
                self._motion.fade_in(row, MOTION.state_ms)

        if folders:
            label = QLabel(i18n.t("conversations.projects"))
            label.setObjectName("folderSectionLabel")
            self._host_layout.insertWidget(insert_at, label)
            insert_at += 1
        for index, folder in enumerate(folders):
            folder_id = str(folder.get("id") or "")
            pending = self._pending_toggles.get(folder_id)
            if pending:
                folder = {**folder, "collapsed": pending[1]}
            members = members_by_folder.get(folder_id, [])
            folder_row = _FolderRow(folder, len(members), index, len(folders))
            folder_row.collapsed_changed.connect(self._emit_folder_state)
            folder_row.new_conversation_clicked.connect(
                self._emit_new_in_folder
            )
            folder_row.rename_clicked.connect(self._emit_folder_rename)
            folder_row.context_policy_changed.connect(self._emit_folder_context)
            folder_row.reorder_clicked.connect(self._emit_folder_reorder)
            folder_row.delete_clicked.connect(self._emit_delete_folder)
            section = QWidget(self._host)
            section.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed,
            )
            section_layout = QVBoxLayout(section)
            section_layout.setContentsMargins(0, 0, 0, 0)
            section_layout.setSpacing(0)
            section_layout.addWidget(folder_row)
            contents = _FolderContents(bool(folder.get("collapsed", False)), section)
            section_layout.addWidget(contents)
            self._host_layout.insertWidget(insert_at, section)
            self._folder_widgets[folder_id] = folder_row
            self._folder_contents[folder_id] = contents
            insert_at += 1
            section.show()
            if not contents._collapsed or folder_id in animation_starts:
                for conv in members:
                    row = self._make_conversation(conv, folders, indented=True)
                    contents._rows_layout.addWidget(row)
                    row.show()
                    if not contents._collapsed:
                        register_conversation(row)
            contents.reveal_from(animation_starts.get(folder_id))

        if folders and ungrouped:
            label = QLabel(i18n.t("conversations.ungrouped"))
            label.setObjectName("folderSectionLabel")
            self._host_layout.insertWidget(insert_at, label)
            insert_at += 1
        self._ungrouped = {conv["id"]: dict(conv) for conv in ungrouped}
        page_size = 24
        if len(ungrouped) <= 2 * page_size:
            for conv in ungrouped:
                row = self._make_conversation(conv, folders, indented=False)
                self._host_layout.insertWidget(insert_at, row)
                row.show()
                register_conversation(row)
                insert_at += 1
        else:
            ids = list(self._ungrouped)
            spacing = self._host_layout.spacing()
            for offset in range(0, len(ids), page_size):
                page = QWidget(self._host)
                page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                layout = QVBoxLayout(page)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.setSpacing(spacing)
                members = ids[offset:offset + page_size]
                self._pending_pages[page] = members
                if offset == 0:
                    self._fill_history_page(page)
                    row_height = self._row_widgets[members[0]].sizeHint().height()
                else:
                    page.setFixedHeight(len(members) * (row_height + spacing) - spacing)
                self._host_layout.insertWidget(insert_at, page)
                page.show()
                insert_at += 1
            self._schedule_page_fill()
        self._rendered_active_id = self._active_id
        self._rendered_projection = projection
        if self._scroll_value_to_restore is not None:
            # Let the scroll area settle its resized content and range first.
            self._scroll_restore_timer.start(0)


# ── Model panel ─────────────────────────────────────────────────────────────

class _ModelRow(QFrame):
    """One model entry — provider tag, label, select button."""

    selected = Signal(str)

    def __init__(
        self, model: dict, is_active: bool,
        reasoning_options: list[dict] | None = None,
    ):
        super().__init__()
        self.setObjectName("modelRow")
        self.setProperty("active", is_active)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._mid = model["id"]
        self._provider = model.get("provider", "")
        self._name_text = str(model.get("label") or model["id"])
        self._sub_text = str(model.get("id", ""))
        if self._provider in LOCAL_PROVIDERS:
            facts = model.get("capabilities") or {}
            details = []
            if model.get("available") is False:
                details.append(i18n.t("models.local_not_served"))
            else:
                context = facts.get("context_window")
                if type(context) is int and context > 0:
                    details.append(i18n.t("models.local_context", count=context))
                if facts.get("vision") is True:
                    details.append(i18n.t("models.local_images"))
                if facts.get("tool_calls") is True:
                    details.append(i18n.t("models.local_tools"))
            if details:
                self._sub_text = " · ".join(details)
                self.setToolTip(self._mid + "\n" + self._sub_text)
        self._reasoning_chip_text = ""
        if reasoning_options is not None:
            self._reasoning_options = list(reasoning_options)
        else:
            try:
                self._reasoning_options = get_reasoning_options(
                    self._provider, self._mid
                )
            except Exception:
                self._reasoning_options = []

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 10, 8)
        row.setSpacing(8)

        prov = QLabel(model.get("provider", "").upper()[:4])
        prov.setObjectName("modelProv")
        prov.setFixedWidth(48)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        name = QLabel(self._name_text)
        name.setObjectName("modelName")
        name.setWordWrap(False)
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sub = QLabel(self._sub_text)
        sub.setObjectName("modelSub")
        sub.setWordWrap(False)
        sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._reasoning_chip = QLabel()
        self._reasoning_chip.setObjectName("modelReasoningChip")
        self._reasoning_chip.setWordWrap(False)
        self._reasoning_chip.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self._reasoning_chip.setVisible(False)
        self._name_label = name
        self._sub_label = sub
        col.addWidget(name)
        col.addWidget(sub)
        col.addWidget(self._reasoning_chip)

        btn = QPushButton(
            "✓ " + i18n.t("models.active") if is_active else i18n.t("models.use")
        )
        btn.setObjectName("modelUse")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setEnabled(not is_active)
        btn.clicked.connect(lambda: self.selected.emit(self._mid))
        btn_width = max(68, btn.fontMetrics().horizontalAdvance(btn.text()) + 34)
        btn.setFixedWidth(btn_width)

        row.addWidget(prov)
        row.addLayout(col, 1)
        self._reasoning_btn = None
        actions = QWidget()
        actions_lay = QHBoxLayout(actions)
        actions_lay.setContentsMargins(0, 0, 0, 0)
        actions_lay.setSpacing(8)
        actions_width = btn_width
        if self._reasoning_options:
            self._reasoning_btn = QPushButton()
            self._reasoning_btn.setObjectName("modelReasoning")
            self._reasoning_btn.setFixedSize(30, 30)
            self._reasoning_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            label = i18n.t("reasoning.tooltip")
            self._reasoning_btn.setToolTip(label)
            self._reasoning_btn.setAccessibleName(label)
            icon_size = QSize(14, 14)
            icon = QPixmap(icon_size * 2)
            icon.setDevicePixelRatio(2)
            icon.fill(Qt.GlobalColor.transparent)
            painter = QPainter(icon)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            paint_gear(painter, 7, 7, 13, PALETTES["neutral"].color("text"))
            painter.end()
            self._reasoning_btn.setIcon(QIcon(icon))
            self._reasoning_btn.setIconSize(icon_size)
            self._reasoning_btn.clicked.connect(self._show_reasoning_menu)
            actions_lay.addWidget(self._reasoning_btn)
            actions_width += 38
            i18n.add_listener(self._retranslate_reasoning)
            self.destroyed.connect(
                lambda: i18n.remove_listener(self._retranslate_reasoning)
            )
        actions_lay.addWidget(btn)
        actions.setFixedWidth(actions_width)
        actions.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        row.addWidget(actions)
        self._refresh_reasoning_chip()

    def _refresh_elided_text(self) -> None:
        for label, full_text in (
            (self._name_label, self._name_text),
            (self._sub_label, self._sub_text),
            (self._reasoning_chip, self._reasoning_chip_text),
        ):
            label.setText(
                label.fontMetrics().elidedText(
                    full_text,
                    Qt.TextElideMode.ElideRight,
                    max(0, label.width()),
                )
            )

    def resizeEvent(self, event):
        self._refresh_elided_text()
        super().resizeEvent(event)

    def _option_label(self, option: dict) -> str:
        key = option.get("label_key")
        if key is None and self._provider == "chatgpt_account":
            # Raw account snapshots have IDs but no OSIA translation keys.
            level = option.get("id")
            candidate = "reasoning.default" if level == "auto" else f"reasoning.{level}"
            if candidate in i18n.TRANSLATIONS:
                key = candidate
        if key:
            return i18n.t(str(key))
        return str(option.get("label") or option.get("id") or "")

    def _explicit_reasoning_option_id(self) -> str:
        option_ids = {
            str(opt.get("id") or "").strip().lower()
            for opt in self._reasoning_options
        }
        try:
            cfg = get_reasoning_settings()
            model_key = model_reasoning_settings_key(self._provider, self._mid)
            selected = (
                (cfg.get("models") or {}).get(model_key, "auto")
                if isinstance(cfg, dict) else "auto"
            )
        except Exception:
            selected = "auto"
        selected = str(selected or "auto").strip().lower()
        return selected if selected in option_ids else "auto"

    def _refresh_reasoning_chip(self) -> None:
        if not self._reasoning_options:
            self._reasoning_chip.setVisible(False)
            return
        selected = self._explicit_reasoning_option_id()
        option = next(
            (
                opt for opt in self._reasoning_options
                if str(opt.get("id") or "").strip().lower() == selected
            ),
            None,
        )
        show = bool(option and not option.get("default"))
        if show:
            label = self._option_label(option)
            self._reasoning_chip_text = i18n.t("reasoning.current_level", level=label)
        else:
            self._reasoning_chip_text = ""
        self._reasoning_chip.setVisible(show)
        if self._reasoning_btn is not None:
            self._reasoning_btn.setProperty("selected", show)
            self._reasoning_btn.style().unpolish(self._reasoning_btn)
            self._reasoning_btn.style().polish(self._reasoning_btn)
        self._refresh_elided_text()

    def _show_reasoning_menu(self) -> None:
        if not self._reasoning_options or self._reasoning_btn is None:
            return
        current = self._explicit_reasoning_option_id()
        menu = QMenu(self)
        menu.setObjectName("reasoningMenu")
        menu.setStyleSheet(themed_stylesheet("""
            QMenu#reasoningMenu {
                background: #0d0b12;
                border: none;
                color: #e8e6f0;
                padding: 6px;
            }
            QMenu#reasoningMenu::item {
                padding: 7px 18px;
                border-radius: 6px;
                font-size: 12px;
            }
            QMenu#reasoningMenu::item:selected {
                background: rgba(196, 181, 245, 0.20);
                color: #ffffff;
            }
        """, get_theme_manager().palette))
        title = menu.addAction(i18n.t("settings.reasoning"))
        title.setEnabled(False)
        menu.addSeparator()
        for option in self._reasoning_options:
            option_id = str(option.get("id") or "").strip().lower()
            label = self._option_label(option)
            prefix = "\u2713 " if option_id == current else "   "
            action = menu.addAction(prefix + label)
            if option_id == "persistent":
                menu.setToolTipsVisible(True)
                action.setToolTip(i18n.t("reasoning.persistent_hint"))
            action.triggered.connect(
                lambda _checked=False, oid=option_id: self._set_reasoning_option(oid)
            )
        pos = self._reasoning_btn.mapToGlobal(
            QPoint(0, self._reasoning_btn.height() + 4)
        )
        menu.exec(pos)

    def _set_reasoning_option(self, option_id: str) -> None:
        option_ids = {
            str(opt.get("id") or "").strip().lower()
            for opt in self._reasoning_options
        }
        option_id = str(option_id or "auto").strip().lower()
        if option_id not in option_ids:
            option_id = "auto"
        model_key = model_reasoning_settings_key(self._provider, self._mid)
        set_model_reasoning_option(model_key, option_id)
        self._refresh_reasoning_chip()

    def _retranslate_reasoning(self) -> None:
        if self._reasoning_btn is not None:
            label = i18n.t("reasoning.tooltip")
            self._reasoning_btn.setToolTip(label)
            self._reasoning_btn.setAccessibleName(label)
        self._refresh_reasoning_chip()


class _InfoBadge(QLabel):
    """Small violet "!" circle (14px) showing a free-tier info tooltip.

    Used next to the provider name on the model panel grid cards and the
    settings provider cards for providers listed in ``FREETIER_INFO_KEYS``.
    The tooltip text is translated via i18n and re-translated in place when
    the UI language changes.
    """

    def __init__(self, i18n_key: str):
        super().__init__("!")
        self.setObjectName("infoBadge")
        self.setFixedSize(14, 14)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._i18n_key = i18n_key
        self._retranslate()
        i18n.add_listener(self._retranslate)
        self.destroyed.connect(lambda: i18n.remove_listener(self._retranslate))

    def _retranslate(self) -> None:
        self.setToolTip(i18n.t(self._i18n_key))


class _FocusTooltipButton(QPushButton):
    """Compact info control whose tooltip is also reachable by keyboard."""

    def focusInEvent(self, event):
        super().focusInEvent(event)
        QToolTip.showText(
            self.mapToGlobal(self.rect().bottomLeft()), self.toolTip(), self
        )

    def focusOutEvent(self, event):
        QToolTip.hideText()
        super().focusOutEvent(event)


class _ProviderGridCard(QFrame):
    """A provider tile in the model panel's first-level grid.

    Shows a colored dot indicator, the provider name and how many models it
    exposes. Clicking it drills into that provider's model list.
    """

    clicked = Signal(str)   # provider key

    def __init__(self, provider: str, color: str, model_count: int):
        super().__init__()
        self.setObjectName("provGridCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._provider = provider

        lay = QVBoxLayout(self)
        lay.setContentsMargins(11, 11, 11, 11)
        lay.setSpacing(5)

        top = QHBoxLayout()
        top.setSpacing(8)
        # Single subtle violet dot for every provider (no per-provider colour).
        dot = QLabel()
        dot.setObjectName("themeDot")
        dot.setFixedSize(8, 8)
        name = QLabel(
            i18n.t("chatgpt_account.title")
            if provider == "chatgpt_account"
            else PROVIDERS.get(provider, {}).get("name") or provider.title()
        )
        name.setObjectName("provGridName")
        top.addWidget(dot)
        top.addWidget(name)
        # Free-tier "!" info badge for providers that have one (Google, Groq).
        freetier_key = FREETIER_INFO_KEYS.get(provider)
        if freetier_key:
            top.addWidget(_InfoBadge(freetier_key))
        top.addStretch()
        lay.addLayout(top)

        count = QLabel(
            i18n.t(
                "models.count_one" if model_count == 1 else "models.count_other",
                count=model_count,
            )
        )
        count.setObjectName("provGridCount")
        lay.addWidget(count)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._provider)
            event.accept()
            return
        super().mousePressEvent(event)


class _ModelPanel(QWidget):
    """Two-level model picker.

    First level is a grid of provider cards; clicking one drills into a list
    of that provider's models with "Use" buttons. A "← Back" button returns
    to the provider grid.
    """

    model_changed = Signal(str, str)
    account_refresh_requested = Signal()
    local_models_refresh_requested = Signal()
    remote_models_refresh_requested = Signal()
    local_rescan_requested = Signal()

    PROVIDER_ORDER = (
        "chatgpt_account", "anthropic", "openai", "deepseek", "google",
        "xai", "groq", "mistral", "openrouter", *LOCAL_PROVIDERS,
    )
    _OPENROUTER_PAGE_SIZE = 48

    def __init__(self):
        super().__init__()
        self._current_model: str | None = None
        self._current_provider: str | None = None
        self._remote: list = []
        self._account_status: dict | None = None
        self._inventory: list[dict] = []
        self._rendered_reasoning = None
        self._view: str | None = None   # None = provider grid, else provider key

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        self._back_btn = QPushButton("←  " + i18n.t("models.back"))
        self._back_btn.setObjectName("backBtn")
        self._back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._back_btn.clicked.connect(self._show_grid)
        self._back_btn.hide()
        self._title = QLabel(i18n.t("models.title"))
        self._title.setObjectName("panelTitle")
        header.addWidget(self._back_btn)
        header.addWidget(self._title)
        header.addStretch()
        self._rescan = QPushButton(i18n.t("models.local_refresh"))
        self._rescan.setObjectName("ghostBtn")
        self._rescan.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rescan.clicked.connect(lambda: self.local_rescan_requested.emit())
        header.addWidget(self._rescan)
        outer.addLayout(header)

        self._sub = QLabel(i18n.t("models.choose_provider_sub"))
        self._sub.setObjectName("panelSub")
        outer.addWidget(self._sub)

        self._model_search = QLineEdit()
        self._model_search.setObjectName("keyInput")
        self._model_search.setClearButtonEnabled(True)
        self._model_search.hide()
        self._model_search.textChanged.connect(self._filter_models)
        self._openrouter_limit = self._OPENROUTER_PAGE_SIZE
        outer.addWidget(self._model_search)

        scroll = QScrollArea()
        scroll.setObjectName("panelScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._host = QWidget()
        # QScrollArea.setWidget() forces autoFillBackground(True) on the host,
        # which paints the default grey palette. Name it so the stylesheet can
        # force it back to transparent and keep the app's dark background.
        self._host.setObjectName("panelHost")
        self._host_layout = QVBoxLayout(self._host)
        self._host_layout.setContentsMargins(0, 0, 6, 0)
        self._host_layout.setSpacing(6)
        self._host_layout.addStretch(1)
        scroll.setWidget(self._host)
        outer.addWidget(scroll, 1)

        # Re-translate the back button + rebuild the current view (grid or model
        # list) so its header, rows and placeholders re-translate on language
        # change.
        i18n.add_listener(self._retranslate)
        self.destroyed.connect(lambda: i18n.remove_listener(self._retranslate))

        self._account_refresh_timer = QTimer(self)
        self._account_refresh_timer.setInterval(5000)
        self._account_refresh_timer.timeout.connect(self._request_visible_refreshes)
        self._content_transition = ContentTransition(self)

    def _retranslate(self) -> None:
        self._back_btn.setText("←  " + i18n.t("models.back"))
        self._rescan.setText(i18n.t("models.local_refresh"))
        self.refresh()

    def set_remote_models(self, remote: list) -> None:
        self._remote = remote or []
        self.set_inventory(build_model_inventory(
            list(get_all_models(remote_models=self._remote)),
            configured_api_providers(load_api_keys()),
            self._account_status,
        ))

    def set_current(self, model_id: str | None, provider: str | None = None) -> None:
        if (
            model_id == self._current_model and provider == self._current_provider
            and self._rendered_reasoning == get_reasoning_settings()
        ):
            return
        self._current_model = model_id
        self._current_provider = provider
        self.refresh()

    def set_account_status(self, status: dict) -> None:
        self._account_status = dict(status or {})
        self.set_inventory(build_model_inventory(
            list(get_all_models(remote_models=self._remote)),
            configured_api_providers(load_api_keys()),
            self._account_status,
        ))

    def set_inventory(self, inventory: list[dict]) -> None:
        """Consume the MainPopup-owned normalized cached inventory."""
        incoming = [
            dict(entry) for entry in inventory if isinstance(entry, dict)
        ]
        if (
            incoming == self._inventory
            and self._rendered_reasoning == get_reasoning_settings()
        ):
            return
        # Detach nested capability/options data from its producer so a later
        # in-place catalog update cannot silently invalidate this comparison.
        self._inventory = deepcopy(incoming)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.remote_models_refresh_requested.emit()
        QTimer.singleShot(50, self, self._request_visible_refreshes)
        self._account_refresh_timer.start()

    def _request_visible_refreshes(self) -> None:
        if not self.isVisible():
            return
        self.account_refresh_requested.emit()
        self.local_models_refresh_requested.emit()

    def hideEvent(self, event):
        self._account_refresh_timer.stop()
        super().hideEvent(event)

    def _account_models(self) -> list[dict]:
        return [
            self._row_model(entry) for entry in self._inventory
            if entry.get("provider_id") == "chatgpt_account"
        ]

    @staticmethod
    def _row_model(entry: dict) -> dict:
        return {
            "id": entry.get("model_id") or "",
            "provider": entry.get("provider_id") or "",
            "label": entry.get("model_display_name") or entry.get("model_id") or "?",
            "reasoning_options": list(entry.get("reasoning_options") or []),
            "available": bool(entry.get("available")),
            "capabilities": entry.get("capabilities") or {},
        }

    def _account_is_visible(self, models: list[dict] | None = None) -> bool:
        usable_models = self._account_models() if models is None else models
        return bool(usable_models)

    # ── Navigation ─────────────────────────────────────────────────────────

    def _show_grid(self) -> None:
        if self._view is None:
            return
        self._content_transition.capture()
        self._view = None
        self.refresh()
        self._content_transition.start()

    def _show_provider(self, provider: str) -> None:
        if self._view == provider:
            return
        self._content_transition.capture()
        if provider in {"openai", "openrouter"}:
            blocked = self._model_search.blockSignals(True)
            self._model_search.clear()
            self._model_search.blockSignals(blocked)
            self._openrouter_limit = self._OPENROUTER_PAGE_SIZE
        self._view = provider
        self.refresh()
        self._content_transition.start()

    def _filter_models(self, _query: str) -> None:
        self._openrouter_limit = self._OPENROUTER_PAGE_SIZE
        if self._view in {"openai", "openrouter"}:
            self.refresh()

    def _show_more_openrouter_models(self) -> None:
        self._openrouter_limit += self._OPENROUTER_PAGE_SIZE
        self.refresh()

    def refresh(self) -> None:
        reasoning = get_reasoning_settings()
        while self._host_layout.count() > 1:
            item = self._host_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        if self._view and not any(
            entry.get("provider_id") == self._view for entry in self._inventory
        ):
            self._view = None
        self._rescan.setVisible(self._view is None or self._view in LOCAL_PROVIDERS)
        if self._view is None:
            self._build_grid()
        else:
            self._build_model_list(self._view)
        self._rendered_reasoning = reasoning

    # ── Level 1: provider grid ──────────────────────────────────────────────

    def _build_grid(self) -> None:
        self._back_btn.hide()
        self._model_search.hide()
        self._title.setText(i18n.t("models.title"))
        self._sub.setText(i18n.t("models.choose_provider_sub"))

        counts: dict[str, int] = {}
        for entry in self._inventory:
            provider_id = str(entry.get("provider_id") or "")
            if provider_id:
                counts[provider_id] = counts.get(provider_id, 0) + 1
        configured = [
            p for p in self.PROVIDER_ORDER
            if counts.get(p)
        ]

        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        cols = 2
        for i, provider in enumerate(configured):
            card = _ProviderGridCard(
                provider,
                PROVIDER_COLORS.get(provider, "#c4b5f5"),
                counts.get(provider, 0),
            )
            card.clicked.connect(self._show_provider)
            grid.addWidget(card, i // cols, i % cols)
        self._host_layout.insertWidget(0, grid_host)

    # ── Level 2: a provider's model list ────────────────────────────────────

    def _build_model_list(self, provider: str) -> None:
        self._back_btn.show()
        self._title.setText(
            i18n.t("chatgpt_account.title")
            if provider == "chatgpt_account"
            else PROVIDERS.get(provider, {}).get("name") or provider.title()
        )
        self._sub.setText(i18n.t("models.pick_model_sub"))
        is_openrouter = provider == "openrouter"
        searchable = provider in {"openai", "openrouter"}
        self._model_search.setVisible(searchable)
        if searchable:
            search_label = i18n.t("models.openrouter_search" if is_openrouter else "models.openai_search")
            self._model_search.setPlaceholderText(search_label)
            self._model_search.setAccessibleName(search_label)

        models = [
            self._row_model(entry) for entry in self._inventory
            if entry.get("provider_id") == provider
        ]
        if provider not in {"openai", "chatgpt_account"}:
            models.sort(key=lambda m: (provider in LOCAL_PROVIDERS and not m["available"], m["label"]))
        remaining = 0
        if searchable:
            terms = self._model_search.text().casefold().split()
            models = [m for m in models if all(
                term in f"{m['label']} {m['id']}".casefold() for term in terms
            )]
        if is_openrouter:
            remaining = max(0, len(models) - self._openrouter_limit)
            models = models[:self._openrouter_limit]

        if not models:
            empty = QLabel(i18n.t("models.openrouter_no_match" if searchable else "models.none_for_provider"))
            empty.setObjectName("panelEmpty")
            self._host_layout.insertWidget(0, empty)
            return

        idx = 0
        for m in models:
            is_account = provider == "chatgpt_account"
            row = _ModelRow(
                m,
                is_active=(
                    m["id"] == self._current_model
                    and provider == self._current_provider
                ),
                reasoning_options=m.get("reasoning_options"),
            )
            if is_openrouter:
                caps = m["capabilities"]
                labels = [m["id"]]
                if caps.get("vision"):
                    labels.append(i18n.t("models.openrouter_images"))
                if caps.get("tool_calls"):
                    labels.append(i18n.t("models.openrouter_tools"))
                row.setToolTip("\n".join(labels))
            row.setEnabled(bool(m.get("available")))
            if is_account:
                row.selected.connect(self._select_account_model)
            else:
                row.selected.connect(
                    lambda model_id, p=provider: self.model_changed.emit(model_id, p)
                )
            self._host_layout.insertWidget(idx, row)
            idx += 1
        if remaining:
            more = QPushButton(i18n.t("models.openrouter_more", count=remaining))
            more.setObjectName("ghostBtn")
            more.clicked.connect(self._show_more_openrouter_models)
            self._host_layout.insertWidget(idx, more)

    def _select_account_model(self, model_id: str) -> None:
        try:
            from osia.chatgpt_account.provider import get_account_provider
            get_account_provider().set_selected_model(str(model_id))
        except Exception:
            return
        if self._account_status is not None:
            self._account_status["selectedModel"] = str(model_id)
        self.model_changed.emit(str(model_id), "chatgpt_account")
        self.refresh()


# ── Settings panel ──────────────────────────────────────────────────────────

class _SettingsCategoryDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:  # noqa: N802 (Qt method name)
        hint = super().sizeHint(option, index)
        view = self.parent()
        # Allow for the horizontal item padding, border and Qt's text inset.
        text_width = max(1, view.viewport().width() - 24)
        metrics = option.fontMetrics
        wrapped = metrics.boundingRect(
            QRect(0, 0, text_width, 0),
            Qt.TextFlag.TextWordWrap.value,
            index.data(Qt.ItemDataRole.DisplayRole),
        )
        hint.setHeight(hint.height() + max(0, wrapped.height() - metrics.height()))
        return hint


class _SettingsNavigationList(QListWidget):
    """Category list whose wheel events stay inside the Settings navigation."""

    def __init__(self):
        super().__init__()
        self.setItemDelegate(_SettingsCategoryDelegate(self))
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt method name)
        pixel_y = event.pixelDelta().y()
        if pixel_y:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - pixel_y)
        else:
            super().wheelEvent(event)
        # QAbstractItemView ignores wheel events at a scroll boundary.  Accept
        # them here so Qt never propagates them into the sibling detail pane.
        event.accept()

    def scrollTo(self, index, hint=None) -> None:  # noqa: N802 (Qt method name)
        """Keep category selection from moving the independently scrolled list."""
        del index, hint


class _SettingsDetailStack(QStackedWidget):
    """Stack used inside the Settings detail scroll area.

    A regular QStackedWidget reports a size hint/minimum from the largest page,
    including hidden pages. In a scroll area's resizable widget this can make one
    wide/tall Settings category force every other category to an oversized child
    geometry; with scrollbars hidden, the viewport clips the content. The detail
    pane only needs the current page's hint, while its minimum must stay soft so
    the scroll area can fit the page to the existing popup width.
    """

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt method name)
        current = self.currentWidget()
        if current is not None:
            return current.sizeHint()
        return super().sizeHint()

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt method name)
        current = self.currentWidget()
        if current is not None:
            return current.hasHeightForWidth()
        return super().hasHeightForWidth()

    def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt method name)
        current = self.currentWidget()
        if current is not None and current.hasHeightForWidth():
            return current.heightForWidth(width)
        return super().heightForWidth(width)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt method name)
        return QSize(0, 0)

class _ProviderCard(QFrame):
    """One AI provider as a compact configuration card.

    A "Get API key" row at the top opens the provider's official key page in
    the system browser. Beneath it, a row holds the provider name, an API-key
    input and a Save button (which flashes green once the key is persisted).
    Every provider authenticates with its API
    key only — there is no OAuth.
    """

    saved = Signal(str)            # provider

    def __init__(self, provider: str):
        super().__init__()
        self.setObjectName("providerCard")
        self._provider = provider

        cfg = PROVIDERS[provider]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # "Get API key" row: label + Browse button that opens the provider's
        # official key page in the system browser.
        key_url = PROVIDER_KEY_URLS.get(provider)
        if key_url:
            get_row = QHBoxLayout()
            get_row.setSpacing(8)
            self._get_key_label = QLabel(i18n.t("provider.get_key"))
            self._get_key_label.setObjectName("providerSub")
            self._browse_btn = QPushButton(i18n.t("provider.browse"))
            self._browse_btn.setObjectName("ghostBtn")
            self._browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._browse_btn.clicked.connect(self._on_browse)
            get_row.addWidget(self._get_key_label)
            get_row.addStretch()
            get_row.addWidget(self._browse_btn)
            layout.addLayout(get_row)
        else:
            self._get_key_label = None
            self._browse_btn = None

        # Compact row: name + key input + Save
        key_row = QHBoxLayout()
        key_row.setSpacing(8)

        name = QLabel("Claude API" if provider == "anthropic" else cfg["name"])
        name.setObjectName("providerName")
        name.setMinimumWidth(72)

        self._key_input = QLineEdit()
        self._key_input.setObjectName("keyInput")
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setPlaceholderText(
            i18n.t("provider.key_placeholder", name=cfg["name"])
        )
        self._save_btn = QPushButton(i18n.t("provider.save"))
        self._save_btn.setObjectName("saveBtn")
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.clicked.connect(self._on_save)

        key_row.addWidget(name)
        # Free-tier "!" info badge for providers that have one (Google, Groq).
        freetier_key = FREETIER_INFO_KEYS.get(provider)
        if freetier_key:
            key_row.addWidget(_InfoBadge(freetier_key))
        key_row.addWidget(self._key_input, 1)
        key_row.addWidget(self._save_btn)
        layout.addLayout(key_row)
        self._storage_error = QLabel(i18n.t("settings.storage_failed"))
        self._storage_error.setObjectName("settingsError")
        self._storage_error.setWordWrap(True)
        self._storage_error.hide()
        layout.addWidget(self._storage_error)

        self._workspace_input = None
        self._grok_api_note = None
        if provider == "xai":
            self._grok_api_note = QLabel(i18n.t("grok_api.account_notice"))
            self._grok_api_note.setObjectName("providerSub")
            self._grok_api_note.setWordWrap(True)
            layout.addWidget(self._grok_api_note)
        self._claude_api_note = None
        if provider == "anthropic":
            self._claude_api_note = QLabel(i18n.t("claude_api.billing"))
            self._claude_api_note.setObjectName("providerSub")
            self._claude_api_note.setWordWrap(True)
            layout.addWidget(self._claude_api_note)
            self._workspace_input = QLineEdit()
            self._workspace_input.setObjectName("keyInput")
            self._workspace_input.setText(str(get_setting("anthropic_workspace_id", "") or ""))
            self._workspace_input.setPlaceholderText(i18n.t("claude_api.workspace"))
            self._workspace_input.setAccessibleName(i18n.t("claude_api.workspace"))
            self._workspace_input.setToolTip(i18n.t("claude_api.workspace_info"))
            layout.addWidget(self._workspace_input)

        # Re-translate in place when the UI language changes.
        i18n.add_listener(self._retranslate)
        self.destroyed.connect(lambda: i18n.remove_listener(self._retranslate))

    def _retranslate(self) -> None:
        cfg = PROVIDERS[self._provider]
        if self._get_key_label is not None:
            self._get_key_label.setText(i18n.t("provider.get_key"))
        if self._browse_btn is not None:
            self._browse_btn.setText(i18n.t("provider.browse"))
        self._key_input.setPlaceholderText(
            i18n.t("provider.key_placeholder", name=cfg["name"])
        )
        if self._workspace_input is not None:
            self._workspace_input.setPlaceholderText(i18n.t("claude_api.workspace"))
            self._workspace_input.setAccessibleName(i18n.t("claude_api.workspace"))
            self._workspace_input.setToolTip(i18n.t("claude_api.workspace_info"))
            self._claude_api_note.setText(i18n.t("claude_api.billing"))
        if self._grok_api_note is not None:
            self._grok_api_note.setText(i18n.t("grok_api.account_notice"))
        self._storage_error.setText(i18n.t("settings.storage_failed"))
        # Don't clobber the transient "Saved ✓" flash.
        if not self._save_btn.property("saved"):
            self._save_btn.setText(i18n.t("provider.save"))

    def _on_browse(self) -> None:
        url = PROVIDER_KEY_URLS.get(self._provider)
        if url:
            try:
                webbrowser.open(url)
            except Exception:
                pass

    def set_key(self, key: str) -> None:
        self._key_input.setText(key or "")
        if self._workspace_input is not None:
            self._workspace_input.setText(str(get_setting("anthropic_workspace_id", "") or ""))

    def current_key(self) -> str:
        return self._key_input.text().strip()

    def _on_save(self) -> None:
        key = self.current_key()
        try:
            with settings_transaction():
                if self._workspace_input is not None:
                    # Check the credential store before changing the workspace.
                    load_api_keys()
                    set_setting("anthropic_workspace_id", self._workspace_input.text().strip())
                set_api_key(self._provider, key)
        except (OSError, ValueError):
            self._save_btn.setProperty("saved", False)
            self._save_btn.setText(i18n.t("provider.save"))
            self._save_btn.style().unpolish(self._save_btn)
            self._save_btn.style().polish(self._save_btn)
            self._storage_error.show()
            return
        self._storage_error.hide()
        self._flash_saved()
        self.saved.emit(self._provider)

    def _flash_saved(self) -> None:
        self._save_btn.setText(i18n.t("provider.saved"))
        self._save_btn.setProperty("saved", True)
        self._save_btn.style().unpolish(self._save_btn)
        self._save_btn.style().polish(self._save_btn)

        def restore():
            self._save_btn.setProperty("saved", False)
            self._save_btn.setText(i18n.t("provider.save"))
            self._save_btn.style().unpolish(self._save_btn)
            self._save_btn.style().polish(self._save_btn)

        QTimer.singleShot(1500, self, restore)


class _TokenDialog(QDialog):
    """Small modal that reveals a mobile token in clear text until closed.

    Used by both the "Show" and "Regenerate" actions in the Mobile Connection
    section. The token is shown in a read-only, selectable field with a Copy
    button; closing the dialog leaves the section's masked display untouched.
    """

    def __init__(self, parent, title: str, token: str):
        super().__init__(parent)
        self.setObjectName("tokenDialog")
        # The parent popup is WindowStaysOnTopHint|Tool — a modal child that is
        # not itself always-on-top can paint BEHIND it on some X11/Wayland WMs,
        # which reads as a frozen UI (modal blocks input but the dialog hides).
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("dialogCard")
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        title_label = QLabel(title)
        title_label.setObjectName("dialogTitle")
        lay.addWidget(title_label)

        self._field = QLineEdit(token)
        self._field.setObjectName("keyInput")
        self._field.setReadOnly(True)
        self._field.setMinimumWidth(300)
        self._field.setCursorPosition(0)
        lay.addWidget(self._field)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch()
        self._copy_btn = QPushButton(i18n.t("settings.copy"))
        self._copy_btn.setObjectName("ghostBtn")
        self._copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_btn.clicked.connect(self._on_copy)
        close_btn = QPushButton(i18n.t("settings.close"))
        close_btn.setObjectName("primaryBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(self._copy_btn)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

    def _on_copy(self) -> None:
        QApplication.clipboard().setText(self._field.text())
        self._copy_btn.setText(i18n.t("settings.copied"))
        QTimer.singleShot(
            1500, self, lambda: self._copy_btn.setText(i18n.t("settings.copy"))
        )

    def showEvent(self, event):
        super().showEvent(event)
        # Center over the parent window (the popup is frameless/always-on-top).
        parent = self.parent()
        if parent is not None:
            geo = parent.window().frameGeometry()
            self.move(geo.center() - self.rect().center())
        # Guarantee the dialog surfaces above the always-on-top parent.
        self.raise_()
        self.activateWindow()


class _PopoverDialog(QDialog):
    """Frameless, dark, always-on-top modal used as a settings popover/flyout.

    Shares the premium ``dialogCard`` styling with :class:`_TokenDialog`.
    Subclasses fill ``self._card_layout``; this base handles the window flags,
    translucent background and the "surface above the always-on-top parent"
    placement (anchored under a trigger widget when one is given, else centred).
    """

    def __init__(self, parent, anchor=None):
        super().__init__(parent)
        self._anchor = anchor
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("dialogCard")
        outer.addWidget(card)
        self._card_layout = QVBoxLayout(card)
        self._card_layout.setContentsMargins(18, 16, 18, 16)
        self._card_layout.setSpacing(10)

    def showEvent(self, event):
        super().showEvent(event)
        anchor = self._anchor
        placed = False
        try:
            if anchor is not None and anchor.isVisible():
                # Flush the popover just under its trigger, left edges aligned,
                # nudged on-screen if it would spill past the screen edge.
                gp = anchor.mapToGlobal(QPoint(0, anchor.height() + 6))
                screen = QGuiApplication.screenAt(gp) or QGuiApplication.primaryScreen()
                avail = screen.availableGeometry()
                x = min(gp.x(), avail.right() - self.width() - 8)
                x = max(avail.left() + 8, x)
                y = min(gp.y(), avail.bottom() - self.height() - 8)
                self.move(x, max(avail.top() + 8, y))
                placed = True
        except Exception:
            placed = False
        if not placed:
            parent = self.parent()
            if parent is not None:
                geo = parent.window().frameGeometry()
                self.move(geo.center() - self.rect().center())
        self.raise_()
        self.activateWindow()


class _PairingQrDialog(_PopoverDialog):
    """In-memory QR view for exactly one currently active pairing token."""

    def __init__(self, parent, token: str, anchor=None):
        super().__init__(parent, anchor=anchor)
        self.setObjectName("pairingQrDialog")
        self._token = token
        self._active = True

        title = QLabel(i18n.t("settings.qr_title"))
        title.setObjectName("dialogTitle")
        self._card_layout.addWidget(title)

        help_label = QLabel(i18n.t("settings.qr_help"))
        help_label.setObjectName("sectionDesc")
        help_label.setWordWrap(True)
        help_label.setMaximumWidth(300)
        self._card_layout.addWidget(help_label)

        self._qr_label = QLabel()
        self._qr_label.setObjectName("pairingQrImage")
        self._qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr_label.setFixedSize(268, 268)
        self._qr_label.setStyleSheet(
            "QLabel#pairingQrImage { background: white; border-radius: 10px; "
            "padding: 8px; color: #1a1a1a; }"
        )
        self._qr_label.setPixmap(_pairing_qr_pixmap(token))
        self._card_layout.addWidget(
            self._qr_label, alignment=Qt.AlignmentFlag.AlignHCenter
        )

        close_btn = QPushButton(i18n.t("settings.close"))
        close_btn.setObjectName("primaryBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        self._card_layout.addWidget(
            close_btn, alignment=Qt.AlignmentFlag.AlignRight
        )

        self._token_watch = QTimer(self)
        self._token_watch.setInterval(500)
        self._token_watch.timeout.connect(self._invalidate_if_rotated)
        self._token_watch.start()

    def _invalidate_if_rotated(self) -> None:
        if not self._active or load_mobile_token() == self._token:
            return
        self._active = False
        self._token = ""
        self._token_watch.stop()
        self._qr_label.clear()
        self._qr_label.setText(i18n.t("settings.qr_inactive"))
        self._qr_label.setWordWrap(True)

    def done(self, result: int) -> None:
        self._token_watch.stop()
        self._token = ""
        self._qr_label.clear()
        super().done(result)


class _MemoryEditDialog(_PopoverDialog):
    """Small settings popover for editing one local memory entry."""

    _TYPES = ("route", "preference", "fact", "workflow", "contact", "shortcut")
    _CATEGORIES = (
        "app", "site", "deep_link", "folder", "file", "game",
        "user", "workflow", "contact", "other",
    )
    _KINDS = ("path", "url", "uri", "steam_appid", "text", "steps")

    def __init__(self, parent, entry: dict, anchor=None):
        super().__init__(parent, anchor=anchor)
        self.setObjectName("memoryEditDialog")
        try:
            self._entry = json.loads(json.dumps(entry, ensure_ascii=False))
        except Exception:
            self._entry = dict(entry or {})
        self.saved_entry = None

        lay = self._card_layout
        title = QLabel(i18n.t(
            "settings.memory_edit_title" if entry.get("id") else "settings.memory.new"
        ))
        title.setObjectName("dialogTitle")
        lay.addWidget(title)
        lay.setSpacing(7)
        scroll = QScrollArea()
        scroll.setObjectName("memoryEditorScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self._fields = QVBoxLayout(body)
        self._fields.setContentsMargins(0, 0, 8, 0)
        self._fields.setSpacing(6)
        scroll.setWidget(body)
        lay.addWidget(scroll)

        self._type_combo = self._combo(self._TYPES, self._entry.get("type", "fact"))
        self._category_combo = self._combo(
            self._CATEGORIES, self._entry.get("category", "user")
        )
        value = self._entry.get("value") if isinstance(self._entry.get("value"), dict) else {}
        self._kind_combo = self._combo(self._KINDS, value.get("kind", "text"))

        self._title_input = self._line(
            "settings.memory_field_title", self._entry.get("title", "")
        )
        self._key_input = self._line(
            "settings.memory_field_key", self._entry.get("key", "")
        )
        self._labeled_widget("settings.memory_field_type", self._type_combo)
        self._labeled_widget("settings.memory_field_category", self._category_combo)
        self._labeled_widget("settings.memory_field_value_kind", self._kind_combo)

        self._value_edit = QTextEdit()
        self._value_edit.setObjectName("mdEditor")
        self._value_edit.setMinimumSize(310, 105)
        data = value.get("data", "")
        self._value_edit.setAcceptRichText(False)
        if value.get("kind") == "steps" and isinstance(data, list) and all(
            isinstance(item, str) and "\n" not in item for item in data
        ):
            initial = "\n".join(data)
        elif isinstance(data, (dict, list)):
            initial = json.dumps(data, ensure_ascii=False, indent=2)
        else:
            initial = str(data)
        self._value_edit.setPlainText(initial)
        self._original_value_text = self._value_edit.toPlainText()
        self._kind_combo.currentIndexChanged.connect(self._set_value_hint)
        self._set_value_hint()
        self._labeled_widget("settings.memory_field_value", self._value_edit)
        available = self.screen().availableGeometry()
        scroll.setMinimumWidth(min(348, available.width() - 54))
        scroll.setMinimumHeight(min(body.minimumSizeHint().height() + 4,
                                    max(120, available.height() - 190)))

        self._error = QLabel("")
        self._error.setTextFormat(Qt.TextFormat.PlainText)
        self._error.setObjectName("providerSub")
        self._error.setWordWrap(True)
        self._error.setStyleSheet(
            f"color: {get_theme_manager().palette.error};"
        )
        lay.addWidget(self._error)

        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton(i18n.t("settings.close"))
        cancel.setObjectName("ghostBtn")
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        save = QPushButton(i18n.t("provider.save"))
        save.setObjectName("primaryBtn")
        save.setCursor(Qt.CursorShape.PointingHandCursor)
        save.clicked.connect(self._on_save)
        row.addWidget(cancel)
        row.addWidget(save)
        lay.addLayout(row)

    def _combo(self, values: tuple[str, ...], current) -> QComboBox:
        combo = QComboBox()
        combo.setObjectName("voiceCombo")
        for value in values:
            combo.addItem(i18n.t(f"settings.memory.{value}"), value)
        selected = str(current or "").strip().lower()
        for idx, value in enumerate(values):
            if value == selected:
                combo.setCurrentIndex(idx)
                break
        return combo

    def _line(self, label_key: str, value) -> QLineEdit:
        line = QLineEdit(str(value or ""))
        line.setObjectName("keyInput")
        line.setMinimumWidth(320)
        self._labeled_widget(label_key, line)
        return line

    def _labeled_widget(self, label_key: str, widget: QWidget) -> None:
        label = QLabel(i18n.t(label_key))
        label.setObjectName("providerSub")
        label.setBuddy(widget)
        widget.setAccessibleName(label.text())
        self._fields.addWidget(label)
        self._fields.addWidget(widget)

    def _set_value_hint(self) -> None:
        self._value_edit.setPlaceholderText(
            i18n.t("settings.memory.steps_hint") if self._kind_combo.currentData() == "steps" else ""
        )

    def _edited_value_data(self):
        raw = self._value_edit.toPlainText()
        kind = self._kind_combo.currentData() or "text"
        original = self._entry.get("value") or {}
        if kind == original.get("kind") and raw == self._original_value_text:
            return original.get("data")
        raw = raw.strip()
        if kind == "steps":
            if raw.startswith(("[", "{")):
                data = json.loads(raw)
                if not isinstance(data, (dict, list)):
                    raise ValueError("Invalid steps")
                return data
            return [line.strip() for line in raw.splitlines() if line.strip()]
        if kind == original.get("kind") and isinstance(original.get("data"), (dict, list)):
            return json.loads(raw)
        return raw

    def _on_save(self) -> None:
        try:
            updated = json.loads(json.dumps(self._entry, ensure_ascii=False))
            updated["type"] = self._type_combo.currentData() or "fact"
            updated["category"] = self._category_combo.currentData() or "other"
            updated["key"] = self._key_input.text().strip()
            updated["title"] = self._title_input.text().strip()
            updated["value"] = {
                "kind": self._kind_combo.currentData() or "text",
                "data": self._edited_value_data(),
            }
            updated["source"] = "explicit_user"
            store = default_memory_store()
            saved = store.upsert_entry(updated, expected_updated_at=self._entry.get("updated_at"))
            if not store.get_entry(saved["id"]):
                raise MemoryConflictError()
            self.saved_entry = saved
            self.accept()
        except MemoryConflictError:
            self._error.setText(i18n.t("settings.memory.conflict"))
        except MemorySecretError:
            self._error.setText(i18n.t("settings.memory.secret"))
        except (MemoryValidationError, ValueError):
            self._error.setText(i18n.t("settings.memory.invalid"))
        except Exception:
            self._error.setText(i18n.t("settings.memory_save_failed", error=""))


class _MemoryConfirmDialog(_PopoverDialog):
    """Small confirmation popover for destructive memory actions."""

    def __init__(self, parent, title_key: str, body_key: str, action_key: str, anchor=None):
        super().__init__(parent, anchor=anchor)
        title = QLabel(i18n.t(title_key))
        title.setObjectName("dialogTitle")
        self._card_layout.addWidget(title)

        body = QLabel(i18n.t(body_key))
        body.setObjectName("sectionSub")
        body.setWordWrap(True)
        body.setMaximumWidth(340)
        self._card_layout.addWidget(body)

        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton(i18n.t("settings.close"))
        cancel.setObjectName("ghostBtn")
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        action = QPushButton(i18n.t(action_key))
        action.setObjectName("memoryDangerAction")
        action.setCursor(Qt.CursorShape.PointingHandCursor)
        action.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(action)
        self._card_layout.addLayout(row)


class _MemoryClearDialog(_MemoryConfirmDialog):
    """Confirmation popover for clearing local OSIA memory."""

    def __init__(self, parent, anchor=None):
        super().__init__(
            parent,
            "settings.memory_clear_title",
            "settings.memory_clear_confirm",
            "settings.memory_clear_all",
            anchor=anchor,
        )


class _ApiKeyFallbackDialog(_PopoverDialog):
    """Popover to edit a provider's ordered API-key fallback hierarchy.

    Row 1 is the primary key; the rest are tried in order on a 429/auth error
    (see :meth:`OSIAAgent._activate_next_api_key`). Keys are masked. On close
    the cleaned list is persisted to ``api_key_fallbacks[provider]`` in
    settings.json (the provider entry is dropped when no key remains).
    """

    def __init__(self, parent, provider: str, provider_name: str,
                 keys: list, anchor=None):
        super().__init__(parent, anchor=anchor)
        self.setObjectName("apiKeyDialog")
        self._provider = provider
        self._saved_keys = list(keys or [])
        self._keys = [str(k) for k in keys] if keys else [get_api_key(provider) or ""]
        self._initial_keys = [k.strip() for k in self._keys if k.strip()]

        lay = self._card_layout
        title = QLabel(i18n.t("api_keys.dialog_title", name=provider_name))
        title.setObjectName("dialogTitle")
        lay.addWidget(title)
        sub = QLabel(i18n.t("api_keys.dialog_sub"))
        sub.setObjectName("sectionSub")
        sub.setWordWrap(True)
        sub.setMaximumWidth(360)
        lay.addWidget(sub)

        host = QWidget()
        self._rows_host = QVBoxLayout(host)
        self._rows_host.setContentsMargins(0, 0, 0, 0)
        self._rows_host.setSpacing(6)
        lay.addWidget(host)

        add_btn = QPushButton("＋ " + i18n.t("api_keys.add"))
        add_btn.setObjectName("ghostBtn")
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_btn.clicked.connect(self._on_add)
        lay.addWidget(add_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._save_error = QLabel()
        self._save_error.setObjectName("settingsError")
        self._save_error.setTextFormat(Qt.TextFormat.PlainText)
        self._save_error.setWordWrap(True)
        self._save_error.setMaximumWidth(360)
        self._save_error.hide()
        lay.addWidget(self._save_error)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel = QPushButton(i18n.t("settings.close_cancel"))
        cancel.setObjectName("ghostBtn")
        cancel.clicked.connect(self.reject)
        btn_row.addWidget(cancel)
        close_btn = QPushButton(i18n.t("provider.save"))
        close_btn.setObjectName("primaryBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        self._render_rows()

    def _render_rows(self) -> None:
        while self._rows_host.count():
            item = self._rows_host.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        for i, key in enumerate(self._keys):
            self._rows_host.addWidget(self._build_row(i, key))

    def _build_row(self, index: int, key: str) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        label = QLabel(i18n.t("api_keys.primary") if index == 0
                       else i18n.t("api_keys.fallback_n", n=index))
        label.setObjectName("fieldLabel")
        label.setMinimumWidth(74)
        label.setWordWrap(True)
        inp = QLineEdit(key)
        inp.setObjectName("keyInput")
        inp.setEchoMode(QLineEdit.EchoMode.Password)
        inp.setMinimumWidth(220)
        inp.setPlaceholderText(i18n.t("api_keys.key_placeholder"))
        inp.textChanged.connect(lambda txt, i=index: self._on_text(i, txt))
        rm = QPushButton("✕")
        rm.setObjectName("convDel")
        rm.setFixedSize(28, 28)
        rm.setCursor(Qt.CursorShape.PointingHandCursor)
        rm.clicked.connect(lambda _=False, i=index: self._on_remove(i))
        # The list must always keep at least one slot (the primary).
        rm.setEnabled(len(self._keys) > 1)
        h.addWidget(label)
        h.addWidget(inp, 1)
        h.addWidget(rm)
        return row

    def _on_text(self, index: int, txt: str) -> None:
        if 0 <= index < len(self._keys):
            self._keys[index] = txt

    def _on_add(self) -> None:
        self._keys.append("")
        self._render_rows()

    def _on_remove(self, index: int) -> None:
        if 0 <= index < len(self._keys) and len(self._keys) > 1:
            self._keys.pop(index)
            self._render_rows()

    def _persist(self) -> bool:
        cleaned = [k.strip() for k in self._keys if k and k.strip()]
        if cleaned == self._initial_keys:
            return True
        with settings_transaction():
            fallbacks = dict(get_setting("api_key_fallbacks", {}) or {})
            if fallbacks.get(self._provider, []) != self._saved_keys:
                self._save_error.setText(i18n.t("api_keys.conflict"))
                self._save_error.show()
                return False
            if cleaned:
                fallbacks[self._provider] = cleaned
            else:
                fallbacks.pop(self._provider, None)
            set_setting("api_key_fallbacks", fallbacks)
        return True

    def accept(self):
        try:
            if self._persist():
                super().accept()
        except (OSError, ValueError):
            self._save_error.setText(i18n.t("settings.storage_failed"))
            self._save_error.show()


class _CronConversationDialog(_PopoverDialog):
    """Popover to link a scheduled task to an existing conversation.

    Lists a "None" option plus every stored conversation by title. Choosing a
    row sets :attr:`result_id` and accepts; Esc cancels (leaving it unchanged).
    """

    def __init__(self, parent, current_id, anchor=None):
        super().__init__(parent, anchor=anchor)
        self.setObjectName("convPickerDialog")
        self.result_id = current_id

        lay = self._card_layout
        title = QLabel(i18n.t("cron.conversation_dialog_title"))
        title.setObjectName("dialogTitle")
        lay.addWidget(title)
        sub = QLabel(i18n.t("cron.conversation_dialog_sub"))
        sub.setObjectName("sectionSub")
        sub.setWordWrap(True)
        sub.setMaximumWidth(340)
        lay.addWidget(sub)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("convScroll")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMaximumHeight(280)
        scroll.setMinimumWidth(320)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(4)

        bl.addWidget(self._option_btn(
            i18n.t("cron.conversation_none_option"), None, current_id))
        convs = conversations.list_conversations()
        if not convs:
            empty = QLabel(i18n.t("cron.conversation_empty"))
            empty.setObjectName("providerSub")
            empty.setWordWrap(True)
            bl.addWidget(empty)
        for c in convs:
            cid = c.get("id")
            title_txt = c.get("title") or i18n.t("cron.conversation_none")
            bl.addWidget(self._option_btn(title_txt, cid, current_id))
        bl.addStretch()
        scroll.setWidget(body)
        lay.addWidget(scroll)

    def _option_btn(self, text: str, conv_id, current_id) -> QPushButton:
        marker = "✓  " if conv_id == current_id else "     "
        btn = QPushButton(marker + text)
        btn.setObjectName("convPick")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _=False, cid=conv_id: self._choose(cid))
        return btn

    def _choose(self, conv_id) -> None:
        self.result_id = conv_id
        self.accept()


class _McpCustomDialog(_PopoverDialog):
    """Register a connector without opening a connection in the settings dialog."""

    def __init__(self, parent, anchor=None):
        super().__init__(parent, anchor=anchor)
        self.result_cfg = None
        self.result_token = ""

        title = QLabel(i18n.t("mcp.custom_title"))
        title.setObjectName("dialogTitle")
        self._card_layout.addWidget(title)
        hint = QLabel(i18n.t("mcp.custom_hint"))
        hint.setObjectName("providerSub")
        hint.setWordWrap(True)
        self._card_layout.addWidget(hint)
        self._tabs = QTabBar()
        self._tabs.setObjectName("mcpTransport")
        self._tabs.setDrawBase(False)
        self._tabs.addTab("HTTPS")
        self._tabs.addTab("stdio")
        self._card_layout.addWidget(self._tabs)

        self._labels = {}

        def field(label_key, placeholder_key, password=False):
            label = QLabel(i18n.t(label_key))
            label.setObjectName("providerSub")
            self._card_layout.addWidget(label)
            edit = QLineEdit()
            edit.setObjectName("keyInput")
            edit.setMinimumWidth(290)
            edit.setPlaceholderText(i18n.t(placeholder_key))
            edit.setAccessibleName(label.text())
            label.setBuddy(edit)
            if password:
                edit.setEchoMode(QLineEdit.EchoMode.Password)
            self._labels[edit] = label
            self._card_layout.addWidget(edit)
            return edit

        self._name = field("mcp.field_name", "mcp.field_name_ph")
        self._url = field("mcp.field_url", "mcp.field_url_ph")
        self._command = field("mcp.field_command", "mcp.field_command_ph")
        self._auth = QComboBox()
        self._auth.setObjectName("voiceCombo")
        self._auth.setAccessibleName(i18n.t("mcp.authentication"))
        self._auth.addItem(i18n.t("mcp.auth_none"), "none")
        self._auth.addItem(i18n.t("mcp.field_token"), "token")
        self._auth.addItem("OAuth", "oauth")
        self._card_layout.addWidget(self._auth)
        self._token = field("mcp.field_token", "mcp.field_token_ph", password=True)
        self._token_env = field("mcp.token_env_label", "mcp.field_token_env_ph")

        self._error = QLabel("")
        self._error.setObjectName("providerSub")
        self._error.setWordWrap(True)
        self._error.setStyleSheet(
            f"color: {get_theme_manager().palette.error};"
        )
        self._card_layout.addWidget(self._error)

        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton(i18n.t("settings.close"))
        cancel.setObjectName("ghostBtn")
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        ok = QPushButton(i18n.t("provider.save"))
        ok.setObjectName("primaryBtn")
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.clicked.connect(self._on_ok)
        row.addWidget(cancel)
        row.addWidget(ok)
        self._card_layout.addLayout(row)

        self._transport_auth = [(0, ""), (0, "")]
        self._active_tab = 0
        self._tabs.currentChanged.connect(self._change_transport)
        self._auth.currentIndexChanged.connect(self._show_fields)
        self._show_fields()

    def _change_transport(self, tab):
        self._transport_auth[self._active_tab] = (self._auth.currentIndex(), self._token.text())
        self._active_tab = tab
        auth, token = self._transport_auth[tab]
        self._token.setText(token)
        self._auth.setCurrentIndex(auth)
        self._show_fields()

    def _show_fields(self):
        stdio = self._tabs.currentIndex() == 1
        oauth = self._auth.model().item(2)
        oauth.setEnabled(not stdio)
        if stdio and self._auth.currentData() == "oauth":
            self._auth.setCurrentIndex(0)
        token = self._auth.currentData() == "token"
        for edit, visible in ((self._url, not stdio), (self._command, stdio),
                              (self._token, token), (self._token_env, stdio and token)):
            self._labels[edit].setVisible(visible)
            edit.setVisible(visible)
        self._error.clear()
        self._error.hide()
        self.adjustSize()

    def _on_ok(self) -> None:
        from osia.mcp_client.custom import InvalidServer, server_config
        stdio = self._tabs.currentIndex() == 1
        auth = self._auth.currentData()
        try:
            parts = []
            if stdio:
                command = self._command.text().strip()
                try:
                    parts = QProcess.splitCommand(command) if sys.platform == "win32" else shlex.split(command)
                except ValueError as exc:
                    raise InvalidServer("mcp.err_command") from exc
            self.result_cfg = server_config(
                self._name.text(), "stdio" if stdio else "https",
                url="" if stdio else self._url.text(), command=parts[0] if parts else "", args=parts[1:],
                auth_type=auth, token_env=self._token_env.text() if stdio and auth == "token" else "",
            )
        except InvalidServer as exc:
            self._error.setText(i18n.t(str(exc)))
            self._error.show()
            self.adjustSize()
            return
        self.result_token = self._token.text().strip() if auth == "token" else ""
        self.accept()


class _HierarchyAction(QPushButton):
    """Font-independent arrow or remove control for a model row."""

    def __init__(self, kind: str) -> None:
        super().__init__()
        self.kind = kind
        self.setObjectName("hierarchyRemove" if kind == "remove" else "hierarchyAction")
        self.setFixedSize(30, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        label = i18n.t(f"hierarchy.{kind}")
        self.setToolTip(label)
        self.setAccessibleName(label)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)
        palette = get_theme_manager().palette
        color = "disabled" if not self.isEnabled() else "text"
        if self.kind == "remove" and self.isEnabled() and self.underMouse():
            color = "error"
        pen = QPen(palette.color(color), 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        path = QPainterPath()
        if self.kind == "remove":
            path.moveTo(-4, -4)
            path.lineTo(4, 4)
            path.moveTo(4, -4)
            path.lineTo(-4, 4)
        else:
            direction = -1 if self.kind == "up" else 1
            path.moveTo(0, -5 * direction)
            path.lineTo(0, 5 * direction)
            path.moveTo(-4, direction)
            path.lineTo(0, 5 * direction)
            path.lineTo(4, direction)
        painter.drawPath(path)
        painter.end()


class _SettingsPanel(QWidget):
    """Settings page — organised into three clearly separated provider
    sections plus mobile-token management.

    * Section 1 — AI Providers (text / chat model API keys)
    * Section 2 — Voice Providers (text-to-speech)
    * Section 3 — Whisper Providers (speech-to-text)
    * Mobile Connection — reveal / regenerate the mobile pairing token

    Around them sit the original language selector and startup systemd
    services.
    """

    api_keys_saved = Signal(dict)
    # Emitted when the "Show the floating capsule" toggle changes (WOR-22).
    # The host (osia.main.wake_mode) connects it to the capsule's visibility.
    capsule_visibility_changed = Signal(bool)
    # Emitted when the "Enable wake word" toggle changes. The host
    # (osia.main.wake_mode) connects it to the wake-word detector start/stop.
    wake_word_enabled_changed = Signal(bool)
    # Carries startup-service probe results [(unit, state, enabled), ...] from
    # the background probe thread back onto the GUI thread (WOR perf fix — the
    # probe does slow tasklist/socket calls that must not block the UI).
    _startup_status_ready = Signal(list)
    _startup_change_finished = Signal(str, bool, bool)
    # Carries token-safe native Gmail REST status from a background probe.
    _gmail_rest_status_ready = Signal(dict)
    # Managed ChatGPT account operations always run off the GUI thread.
    _chatgpt_status_ready = Signal(dict)
    _chatgpt_login_ready = Signal(dict)
    chatgpt_status_changed = Signal(dict)
    local_models_refresh_requested = Signal()
    getting_started_requested = Signal()
    _shutdown_finished = Signal(bool)
    _memory_ready = Signal(object)

    # Order AI provider cards appear in Section 1 (Ollama is keyless and shown
    # last as an info-only row).
    _AI_PROVIDER_ORDER = ("anthropic", "openai", "google", "deepseek", "xai", "groq", "mistral", "openrouter")
    _SETTINGS_STATE_TTL = timedelta(seconds=5)
    _CHATGPT_STATUS_TTL = timedelta(seconds=15)
    _STARTUP_STATUS_TTL = timedelta(seconds=5)

    # Active TTS provider options: (settings value, combo label / i18n key).
    _TTS_PROVIDERS = (
        ("local",  "tts.local_option"),
        ("openai", None),               # proper noun — shown verbatim
        ("google", None),
    )
    _TTS_PROVIDER_NAMES = {"openai": "OpenAI", "google": "Google Cloud"}

    # STT model sub-options per provider: (combo label, settings value).
    _STT_LOCAL_MODELS = (("small", "small"), ("medium", "medium"))
    _STT_GROQ_MODELS = (
        ("large-v3-turbo", "whisper-large-v3-turbo"),
        ("large-v3", "whisper-large-v3"),
    )

    # ── Live API (Bloc 4) ──────────────────────────────────────────────────
    # Order Live API providers appear in the selector.
    _LIVEAPI_AVAILABLE = False
    _LIVEAPI_PROVIDER_ORDER = ("google", "openai", "claude")
    # Live API provider value -> verbatim display name (proper nouns, untranslated).
    _LIVEAPI_PROVIDER_NAMES = {
        "google": "Google (Gemini Live)",
        "openai": "OpenAI Realtime API",
        "claude": "Claude Live API",
    }
    # Live API provider value -> AI-provider key store entry it reuses (so the
    # key set in "AI Providers" is shared; no duplicate storage).
    _LIVEAPI_KEY_PROVIDER = {
        "google": "google",
        "openai": "openai",
        "claude": "anthropic",
    }
    # Live API provider value -> selectable live/realtime models: (label, id).
    _LIVEAPI_MODELS = {
        "google": (
            ("gemini-3.1-flash-live", "gemini-3.1-flash-live"),
            ("gemini-2.5-flash-live", "gemini-2.5-flash-live"),
        ),
        "openai": (
            ("gpt-realtime", "gpt-realtime"),
            ("gpt-4o-realtime", "gpt-4o-realtime-preview"),
            ("gpt-4o-mini-realtime", "gpt-4o-mini-realtime-preview"),
        ),
        "claude": (
            ("Claude Opus 4.8 (live)", "claude-opus-4-8-live"),
            ("Claude Sonnet 4.6 (live)", "claude-sonnet-4-6-live"),
        ),
    }
    # Live API provider value -> official live/realtime documentation page,
    # opened by the "Naviguer" button.
    _LIVEAPI_DOCS_URLS = {
        "google": "https://ai.google.dev/gemini-api/docs/live",
        "openai": "https://platform.openai.com/docs/guides/realtime",
        "claude": "https://docs.anthropic.com/en/docs/build-with-claude/streaming",
    }

    def __init__(self, update_controller: UpdateController | None = None):
        super().__init__()

        self._theme = get_theme_manager()
        self._motion = MotionController(
            self,
            reduced_motion=lambda: (
                reduced_motion_requested(self) or not self.isVisible()
            ),
        )
        self._provider_cards: dict[str, _ProviderCard] = {}
        self._tts_cards: dict[str, _ProviderCard] = {}
        self._liveapi_cards: dict[str, _ProviderCard] = {}
        self._remote_models: list = []
        self._mobile_token: str = ""
        self._startup_refresh_guard = False
        # True while a background startup-status probe is in flight, so the 5s
        # timer / repeated shows never pile up overlapping probe threads.
        self._startup_probe_busy = False
        self._startup_probe_stale = False
        self._startup_changes: set[str] = set()
        self._startup_refresh_pending = False
        self._startup_last_probe = datetime.min
        self._startup_status_ready.connect(self._apply_startup_status)
        self._startup_change_finished.connect(self._apply_startup_change)
        self._shutdown_finished.connect(self._on_shutdown_finished)
        self._gmail_rest_status = {
            "status": "disconnected",
            "connected": False,
            "error": "",
            "emailAddress": None,
            "capabilities": {
                "readOnly": False,
                "compose": False,
                "modify": False,
                "composeUpgradeRequired": False,
                "modifyUpgradeRequired": False,
            },
        }
        self._gmail_rest_probe_busy = False
        self._gmail_rest_last_probe = datetime.min
        self._gmail_rest_oauth_busy = False
        self._gmail_rest_credentials_editing = False
        self._gmail_rest_status_ready.connect(self._apply_gmail_rest_status)
        self._chatgpt_probe_busy = False
        self._chatgpt_action_busy = False
        self._chatgpt_last_status = None
        self._chatgpt_last_probe = datetime.min
        self._chatgpt_request_generation = 0
        self._chatgpt_active_probe_generation: int | None = None
        self._chatgpt_refresh_pending = False
        self._chatgpt_retry_view_state: tuple[int, int] | None = None
        self._chatgpt_status_ready.connect(self._apply_chatgpt_status)
        self._chatgpt_login_ready.connect(self._apply_chatgpt_login_action)
        self._chatgpt_file_watcher = QFileSystemWatcher(self)
        self._chatgpt_file_watcher.fileChanged.connect(
            self._on_chatgpt_auth_storage_changed
        )
        self._chatgpt_file_watcher.directoryChanged.connect(
            self._on_chatgpt_auth_storage_changed
        )
        self._configure_chatgpt_file_watcher()
        self._startup_rows: list[tuple[str, QLabel, OsiaSwitch]] = []
        # Guards the autostart toggle against re-entrant stateChanged while it is
        # being reverted (e.g. on an unsupported platform). See WOR-22.
        self._autostart_guard = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        header = QHBoxLayout()
        self._settings_title = QLabel(i18n.t("settings.title"))
        self._settings_title.setObjectName("panelTitle")
        self._settings_title.setWordWrap(True)
        header.addWidget(self._settings_title)
        header.addStretch()
        outer.addLayout(header)

        # WOR-48 P2 — master-detail layout. A category list on the LEFT drives a
        # QStackedWidget on the RIGHT; each stack page groups several of the
        # existing section frames. The section frames are built EXACTLY as before
        # (same builders, same call order) and only reparented into pages — which
        # is invisible to the handlers / _load_state / _retranslate_sections, all
        # of which address widgets via the self._xxx attributes the builders set.
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)

        # LEFT — category navigation.
        self._settings_nav = _SettingsNavigationList()
        self._settings_nav.setObjectName("settingsNav")
        self._settings_nav.setFixedWidth(128)
        self._settings_nav.setAccessibleName(i18n.t("settings.title"))
        self._settings_nav.setWordWrap(True)
        self._settings_nav.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._settings_nav.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        body.addWidget(self._settings_nav)

        # Keep the current category visible while its cards scroll.
        detail = QVBoxLayout()
        detail.setSpacing(8)
        self._settings_category_title = QLabel()
        self._settings_category_title.setObjectName("settingsCategoryTitle")
        self._settings_category_title.setWordWrap(True)
        detail.addWidget(self._settings_category_title)
        self._settings_scroll = QScrollArea()
        self._settings_scroll.setObjectName("settingsScroll")
        self._settings_scroll.setWidgetResizable(True)
        self._settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._settings_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._settings_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )
        self._detail_transition = ContentTransition(self._settings_scroll.viewport())

        self._settings_stack = _SettingsDetailStack()
        self._settings_stack.setObjectName("settingsStack")
        self._settings_extent_refresh_scheduled = False
        self._settings_extent_watchers: set[QWidget] = set()

        # Build every section ONCE, in the original column order, so any
        # construction-time ordering assumptions are preserved unchanged.
        sec_language  = self._build_language_section()
        sec_theme     = self._build_theme_section()
        sec_capsule   = self._build_capsule_section()       # Capsule + autostart
        sec_restart   = self._build_restart_section()       # Controlled relaunch
        sec_guide     = self._build_getting_started_section()
        sec_ai_prov   = self._build_ai_providers_section()  # Section 1
        sec_voice     = self._build_voice_section()         # Section 2 (TTS)
        sec_wake      = self._build_wake_section()           # Wake-word greeting
        sec_stt       = self._build_stt_section()           # Section 3 (STT)
        sec_liveapi   = self._build_liveapi_section()       # Section 4 (Live API)
        sec_hierarchy = self._build_ai_hierarchy_section()  # AI Task Hierarchy
        sec_cron      = self._build_cron_section()          # Scheduled Tasks
        sec_heartbeat = self._build_heartbeat_section()     # Heartbeat
        sec_apikeys   = self._build_apikeys_section()       # API Key Fallback
        from osia.gui.mobile_history import MobileHistorySection
        self._mobile_history = MobileHistorySection()
        sec_mobile    = self._build_mobile_section()        # Mobile Connection
        self._network_permissions = NetworkPermissions()
        sec_startup   = self._build_startup_section()       # Autostart services
        sec_memory    = self._build_memory_section()        # Local Memory
        sec_mcp       = self._build_mcp_section()           # MCP / Connectors (WOR-44)
        sec_legal     = self._build_legal_section()         # Legal versions + links
        sec_donation  = self._build_donation_section()
        if windows_store.is_store_install():
            from osia.gui.store_settings import StoreSettingsSection
            sec_updates = StoreSettingsSection()
        else:
            sec_updates = UpdateSettingsSection(update_controller) if update_controller is not None else None

        # Each category maps to its own Settings page.
        self._settings_pages = [
            ("settings.cat.general",  [sec_language, sec_theme, sec_capsule, sec_restart, sec_guide]),
            ("settings.cat.models",   [sec_ai_prov, sec_hierarchy, sec_apikeys]),
            ("settings.cat.voice",    [sec_voice, sec_stt, sec_liveapi]),
            ("settings.cat.wake",     [sec_wake]),
            ("settings.cat.memory",   [sec_memory]),
            ("settings.cat.mcp",      [sec_mcp]),
            ("settings.cat.mobile",   [sec_mobile, sec_startup, self._mobile_history]),
            ("settings.cat.permissions", [self._network_permissions]),
            ("settings.cat.advanced", [sec_cron, sec_heartbeat]),
            *(([("settings.cat.updates", [sec_updates])]) if sec_updates is not None else []),
            ("settings.cat.legal",    [sec_legal]),
            ("settings.cat.donation", [sec_donation]),
        ]

        for _key, _sections in self._settings_pages:
            page = QWidget()
            # Keep each stack page transparent like the old panelHost so the
            # sections sit on the app's dark glass, not the grey palette.
            page.setObjectName("panelHost")
            page.installEventFilter(self)
            self._settings_extent_watchers.add(page)
            pv = QVBoxLayout(page)
            pv.setContentsMargins(0, 0, 6, 0)
            pv.setSpacing(11)
            for _sec in _sections:
                pv.addWidget(_sec)
                _sec.installEventFilter(self)
                self._settings_extent_watchers.add(_sec)
            pv.addStretch(1)
            self._settings_stack.addWidget(page)
            item = QListWidgetItem(i18n.t(_key))
            item.setToolTip(item.text())
            self._settings_nav.addItem(item)

        self._settings_scroll.setWidget(self._settings_stack)
        detail.addWidget(self._settings_scroll, 1)
        body.addLayout(detail, 1)
        outer.addLayout(body, 1)

        # Wire the nav -> stack, default to the first category.
        self._settings_nav.currentRowChanged.connect(
            self._on_settings_category_changed
        )
        self._settings_nav.setCurrentRow(0)

        # Re-translate this panel's own section chrome on language change.
        i18n.add_listener(self._retranslate_sections)
        # WOR-48 P2 — keep the category-nav labels in sync with the language too
        # (its own small listener, so _retranslate_sections stays untouched).
        i18n.add_listener(self._retranslate_nav)
        self.destroyed.connect(
            lambda: (i18n.remove_listener(self._retranslate_sections),
                     i18n.remove_listener(self._retranslate_nav))
        )

        self._apply_style()
        self._state_loaded_at = datetime.min
        self._state_refresh_scheduled = False
        self._load_state()

        # WOR-48 P3 — cap every combo's minimum width so no page's minimum
        # exceeds the WIDE master-detail viewport (see _cap_combo_width).
        # Combos created later at runtime (_build_hier_row) apply it themselves.
        for _combo in self.findChildren(QComboBox):
            _cap_combo_width(_combo)
            self._guard_settings_wheel(_combo)

        # Refresh startup status while visible.
        self._startup_timer = QTimer(self)
        self._startup_timer.setInterval(5000)
        self._startup_timer.timeout.connect(self._refresh_startup_status)
        self._startup_timer.timeout.connect(self._mobile_history.check_presence)

        # WOR-44 — poll live MCP per-server status (a cheap in-memory snapshot
        # from the manager) while the settings panel is visible, so a pill flips
        # connecting→connected/failed without blocking the UI thread.
        self._mcp_timer = QTimer(self)
        self._mcp_timer.setInterval(1200)
        self._mcp_timer.timeout.connect(self._refresh_mcp_status)

    # ── Section builders ──────────────────────────────────────────────────

    def set_remote_models(self, remote: list) -> None:
        self._remote_models = remote or []
        for category in self._hier_values:
            self._render_hier_category(category)
        if hasattr(self, "_cron_host"):
            self._refresh_cron_models()

    def _on_settings_category_changed(self, row: int) -> None:
        if row < 0:
            return
        self._detail_transition.capture()
        self._settings_category_title.setText(self._settings_nav.item(row).text())
        self._settings_stack.setCurrentIndex(row)
        self._schedule_settings_detail_extent()
        # WOR-198: reset only the independently owned right detail pane.
        self._settings_scroll.verticalScrollBar().setValue(0)
        self._detail_transition.start()
        self._watch_memory()
        self._watch_cron_settings()

    def _schedule_settings_detail_extent(self) -> None:
        if (
            self._settings_extent_refresh_scheduled
            or not hasattr(self, "_settings_stack")
        ):
            return
        self._settings_extent_refresh_scheduled = True
        QTimer.singleShot(0, self, self._sync_settings_detail_extent)

    def _sync_settings_detail_extent(self) -> None:
        if not hasattr(self, "_settings_stack"):
            return
        self._settings_extent_refresh_scheduled = False
        page = self._settings_stack.currentWidget()
        if page is None:
            return
        width = self._settings_scroll.viewport().width()
        if width <= 0:
            return
        if self._settings_stack.currentIndex() == 0:
            direction = (
                QBoxLayout.Direction.LeftToRight if width >= 350
                else QBoxLayout.Direction.TopToBottom
            )
            if self._locale_fields.direction() != direction:
                self._locale_fields.setDirection(direction)
        layout = page.layout()
        if layout is not None:
            layout.activate()
        if page.hasHeightForWidth():
            content_height = page.heightForWidth(width)
        else:
            content_height = page.sizeHint().height()
        content_height = max(0, int(content_height))
        desired_height = max(
            content_height,
            self._settings_scroll.viewport().height(),
        )
        if self._settings_stack.minimumHeight() != content_height:
            self._settings_stack.setMinimumHeight(content_height)
            self._settings_stack.updateGeometry()
        if (
            self._settings_stack.width() != width
            or self._settings_stack.height() != desired_height
        ):
            # QScrollArea may retain the old maximum-page geometry after a
            # hidden Settings stack is first exposed by MainPopup. The current
            # page's size hint alone does not shrink that cached child size.
            # Resize the one content widget to the current page's real extent;
            # the minimum keeps long pages scrollable and short pages fit the
            # viewport without leaving a blank tail from another category.
            self._settings_stack.resize(width, desired_height)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt method name)
        super().resizeEvent(event)
        nav_width = max(96, min(144, round(event.size().width() * 0.25)))
        if self._settings_nav.width() != nav_width:
            self._settings_nav.setFixedWidth(nav_width)
        self._schedule_settings_detail_extent()

    def show_category(self, category_key: str) -> None:
        for row, (key, _sections) in enumerate(self._settings_pages):
            if key == category_key:
                self._settings_nav.setCurrentRow(row)
                self._settings_scroll.verticalScrollBar().setValue(0)
                return

    def show_updates(self) -> None:
        self.show_category("settings.cat.updates")

    def show_answer_settings(self, *, chatgpt: bool = False) -> None:
        self.show_category("settings.cat.models")
        if chatgpt:
            index = self._ai_provider_combo.findData("chatgpt_account")
            if index >= 0:
                self._ai_provider_combo.setCurrentIndex(index)

    def show_mobile_settings(self) -> None:
        self.show_category("settings.cat.mobile")

    def _guard_settings_wheel(self, combo: QComboBox) -> None:
        """Keep a closed Settings combo from consuming the page wheel."""
        combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        combo.installEventFilter(self)

    def _scroll_settings_from_wheel(self, event) -> bool:
        """Apply one wheel event to the Settings detail scrollbar."""
        bar = self._settings_scroll.verticalScrollBar()
        pixel_y = event.pixelDelta().y()
        angle_y = event.angleDelta().y()
        if pixel_y:
            delta = pixel_y
        elif angle_y:
            steps = angle_y / 120.0
            delta = round(steps * max(24, bar.singleStep() * 3))
        else:
            return False
        bar.setValue(bar.value() - delta)
        event.accept()
        return True

    def eventFilter(self, watched, event):  # noqa: N802 (Qt method name)
        if (
            event.type() == QEvent.Type.LayoutRequest
            and watched in getattr(self, "_settings_extent_watchers", ())
        ):
            self._schedule_settings_detail_extent()
        if event.type() == QEvent.Type.Wheel:
            if isinstance(watched, QTimeEdit):
                return self._scroll_settings_from_wheel(event)
            if isinstance(watched, QComboBox):
                # An explicitly opened popup remains a normal Qt item view.
                if watched.view().isVisible():
                    return False
                return self._scroll_settings_from_wheel(event)
        return super().eventFilter(watched, event)

    def _build_language_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._language_title = QLabel(i18n.t("settings.language"))
        self._language_title.setObjectName("sectionTitle")
        self._language_title.setWordWrap(True)
        self._language_sub = QLabel(i18n.t("settings.language_sub"))
        self._language_sub.setObjectName("sectionSub")
        self._language_sub.setWordWrap(True)
        l.addWidget(self._language_title)
        l.addWidget(self._language_sub)
        self._language_desc = QLabel(i18n.t("settings.language_desc"))
        self._language_desc.setObjectName("sectionDesc")
        self._language_desc.setWordWrap(True)
        l.addWidget(self._language_desc)

        self._language_combo = QComboBox()
        self._language_combo.setObjectName("voiceCombo")
        for code, name in i18n.available_languages().items():
            self._language_combo.addItem(name, code)
        self._language_combo.currentIndexChanged.connect(self._on_language_changed)

        self._locale_fields = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._locale_fields.setSpacing(10)
        language_field = QVBoxLayout()
        language_field.setSpacing(5)
        self._language_label = QLabel(i18n.t("settings.language"))
        self._language_label.setObjectName("fieldLabel")
        self._language_label.setWordWrap(True)
        self._language_label.setBuddy(self._language_combo)
        language_field.addWidget(self._language_label)
        language_field.addWidget(self._language_combo)

        time_field = QVBoxLayout()
        time_field.setSpacing(5)
        self._timefmt_label = QLabel(i18n.t("settings.time_format"))
        self._timefmt_label.setObjectName("fieldLabel")
        self._timefmt_label.setWordWrap(True)
        self._timefmt_combo = QComboBox()
        self._timefmt_combo.setObjectName("voiceCombo")
        self._timefmt_combo.addItem(i18n.t("settings.time_format_24h"), "24h")
        self._timefmt_combo.addItem(i18n.t("settings.time_format_12h"), "12h")
        self._timefmt_combo.currentIndexChanged.connect(self._on_time_format_changed)
        self._timefmt_label.setBuddy(self._timefmt_combo)
        time_field.addWidget(self._timefmt_label)
        time_field.addWidget(self._timefmt_combo)
        self._locale_fields.addLayout(language_field, 1)
        self._locale_fields.addLayout(time_field, 1)
        l.addLayout(self._locale_fields)

        # Keep this section's own labels translated on language change.
        i18n.add_listener(self._retranslate_language_section)
        self.destroyed.connect(
            lambda: i18n.remove_listener(self._retranslate_language_section)
        )
        return wrap

    def _build_theme_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        layout = QVBoxLayout(wrap)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        self._theme_title = QLabel(i18n.t("theme.section"))
        self._theme_title.setObjectName("sectionTitle")
        layout.addWidget(self._theme_title)
        self._theme_sub = QLabel(i18n.t("theme.section_sub"))
        self._theme_sub.setObjectName("sectionSub")
        self._theme_sub.setWordWrap(True)
        layout.addWidget(self._theme_sub)
        self._theme_desc = QLabel(i18n.t("theme.section_desc"))
        self._theme_desc.setObjectName("sectionDesc")
        self._theme_desc.setWordWrap(True)
        layout.addWidget(self._theme_desc)

        grid = QGridLayout()
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(7)
        self._theme_group = QButtonGroup(self)
        self._theme_group.setExclusive(True)
        self._theme_buttons: dict[str, QPushButton] = {}
        swatch_size = QSize(18, 12)
        for index, palette in enumerate(PALETTES.values()):
            button = QPushButton(i18n.t(palette.name_key))
            button.setObjectName("themeChoice")
            button.setCheckable(True)
            button.setProperty("themeKey", palette.key)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            preview = QPixmap(swatch_size * 2)
            preview.setDevicePixelRatio(2)
            preview.fill(Qt.GlobalColor.transparent)
            painter = QPainter(preview)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(palette.color("primary"))
            painter.drawRoundedRect(
                QRectF(0, 0, swatch_size.width(), swatch_size.height()), 3, 3,
            )
            painter.end()
            button.setIcon(QIcon(preview))
            button.setIconSize(swatch_size)
            button.clicked.connect(
                lambda checked=False, key=palette.key:
                self._on_theme_selected(key) if checked else None
            )
            self._theme_group.addButton(button)
            self._theme_buttons[palette.key] = button
            grid.addWidget(button, index // 2, index % 2)
        layout.addLayout(grid)
        self._sync_theme_buttons()
        self._theme.theme_changed.connect(self._on_theme_changed)
        return wrap

    def _on_theme_selected(self, key: str) -> None:
        self._theme.set_theme(key)

    def _on_theme_changed(self, _key: str) -> None:
        self._sync_theme_buttons()
        for pill in getattr(self, "_mcp_pills", {}).values():
            state = getattr(pill, "_mcp_state", "disconnected")
            pill._mcp_state = None
            self._set_mcp_pill(pill, state)

    def _sync_theme_buttons(self) -> None:
        for key, button in getattr(self, "_theme_buttons", {}).items():
            blocked = button.blockSignals(True)
            button.setChecked(key == self._theme.key)
            button.blockSignals(blocked)

    def _retranslate_language_section(self) -> None:
        self._language_title.setText(i18n.t("settings.language"))
        self._language_label.setText(i18n.t("settings.language"))
        self._language_sub.setText(i18n.t("settings.language_sub"))
        self._language_desc.setText(i18n.t("settings.language_desc"))
        self._timefmt_label.setText(i18n.t("settings.time_format"))
        self._timefmt_combo.setItemText(0, i18n.t("settings.time_format_24h"))
        self._timefmt_combo.setItemText(1, i18n.t("settings.time_format_12h"))

    def _on_language_changed(self, _idx: int) -> None:
        code = self._language_combo.currentData()
        if code:
            i18n.set_language(code)

    def _on_time_format_changed(self, _idx: int) -> None:
        fmt = self._timefmt_combo.currentData()
        if not fmt:
            return
        set_setting("time_format", fmt)
        # Live-refresh the times shown in this panel (cron daily schedules);
        # the conversation list re-reads the setting when it is next opened.
        self._render_cron()

    def _build_capsule_section(self) -> QFrame:
        """Floating-capsule controls (WOR-22): show/hide it + launch at login."""
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._capsule_title = QLabel(i18n.t("settings.capsule"))
        self._capsule_title.setObjectName("sectionTitle")
        self._capsule_title.setWordWrap(True)
        self._capsule_sub = QLabel(i18n.t("settings.capsule_sub"))
        self._capsule_sub.setObjectName("sectionSub")
        self._capsule_sub.setWordWrap(True)
        self._capsule_desc = QLabel(i18n.t("settings.capsule_desc"))
        self._capsule_desc.setObjectName("sectionDesc")
        self._capsule_desc.setWordWrap(True)
        l.addWidget(self._capsule_title)
        l.addWidget(self._capsule_sub)
        l.addWidget(self._capsule_desc)

        # Toggle: show / hide the floating capsule window.
        show_row = QHBoxLayout()
        self._show_capsule_label = QLabel(i18n.t("settings.show_capsule"))
        self._show_capsule_label.setObjectName("providerName")
        self._show_capsule_label.setWordWrap(True)
        self._capsule_shortcut = QLabel("Ctrl + Alt + O")
        self._capsule_shortcut.setObjectName("sectionDesc")
        shortcut_help = i18n.t("settings.osia_window_shortcut")
        self._capsule_shortcut.setToolTip(shortcut_help)
        self._capsule_shortcut.setAccessibleDescription(shortcut_help)
        self._show_capsule_toggle = OsiaSwitch()
        self._show_capsule_toggle.stateChanged.connect(
            self._on_show_capsule_changed
        )
        show_row.addWidget(self._show_capsule_label)
        show_row.addWidget(self._capsule_shortcut)
        show_row.addStretch()
        show_row.addWidget(self._show_capsule_toggle)
        l.addLayout(show_row)

        # Toggle: launch OSIA (wake mode) automatically at login.
        auto_row = QHBoxLayout()
        self._autostart_label = QLabel(i18n.t("settings.autostart_gui"))
        self._autostart_label.setObjectName("providerName")
        self._autostart_label.setWordWrap(True)
        self._autostart_toggle = OsiaSwitch()
        self._autostart_toggle.stateChanged.connect(self._on_autostart_changed)
        auto_row.addWidget(self._autostart_label)
        auto_row.addStretch()
        auto_row.addWidget(self._autostart_toggle)
        l.addLayout(auto_row)

        return wrap

    def _on_show_capsule_changed(self, _state) -> None:
        checked = self._show_capsule_toggle.isChecked()
        set_setting("show_capsule", checked)
        self.capsule_visibility_changed.emit(checked)

    def _on_autostart_changed(self, _state) -> None:
        if self._autostart_guard:
            return
        checked = self._autostart_toggle.isChecked()
        ok = set_autostart(checked)
        if not ok:
            # Unsupported platform (Windows/Mac stub) or a write failure —
            # revert the toggle so it keeps reflecting the real state.
            self._autostart_guard = True
            self._autostart_toggle.setChecked(not checked)
            self._autostart_guard = False

    def _build_restart_section(self) -> QFrame:
        """Controlled desktop relaunch without changing background services."""
        wrap = QFrame()
        wrap.setObjectName("section")
        layout = QVBoxLayout(wrap)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        self._restart_title = QLabel(i18n.t("settings.restart"))
        self._restart_title.setObjectName("sectionTitle")
        self._restart_title.setWordWrap(True)
        self._restart_sub = QLabel(i18n.t("settings.restart_sub"))
        self._restart_sub.setObjectName("sectionSub")
        self._restart_sub.setWordWrap(True)
        self._restart_desc = QLabel(i18n.t("settings.restart_desc"))
        self._restart_desc.setObjectName("sectionDesc")
        self._restart_desc.setWordWrap(True)
        layout.addWidget(self._restart_title)
        layout.addWidget(self._restart_sub)
        layout.addWidget(self._restart_desc)

        self._restart_status = QLabel()
        self._restart_status.setObjectName("sectionSub")
        self._restart_status.setWordWrap(True)
        self._restart_status.hide()
        layout.addWidget(self._restart_status)

        self._restart_btn = QPushButton(i18n.t("settings.restart_button"))
        self._restart_btn.setObjectName("primaryBtn")
        self._restart_btn.clicked.connect(self._on_restart_clicked)
        layout.addWidget(self._restart_btn)
        self._close_osia_btn = QPushButton(i18n.t("settings.close_button"))
        self._close_osia_btn.setObjectName("destructiveSecondaryBtn")
        self._close_osia_btn.setAccessibleName(i18n.t("settings.close_button"))
        self._close_osia_btn.clicked.connect(self._on_close_osia_clicked)
        layout.addWidget(self._close_osia_btn)
        self._restart_pending = False
        self._shutdown_pending = False
        self._power_status_key = ""
        return wrap

    def _on_restart_clicked(self) -> None:
        """Confirm once, prepare the coordinator, then quit Qt gracefully."""
        if self._restart_pending or self._shutdown_pending:
            return
        answer = QMessageBox.question(
            self,
            i18n.t("settings.restart_confirm_title"),
            i18n.t("settings.restart_confirm_text"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self._restart_pending = True
        self._restart_btn.setEnabled(False)
        self._close_osia_btn.setEnabled(False)
        self._power_status_key = "settings.restart_pending"
        self._restart_status.setText(i18n.t(self._power_status_key))
        self._restart_status.show()
        try:
            from osia.relaunch import prepare_relaunch

            prepare_relaunch()
        except Exception:
            self._restart_pending = False
            self._restart_btn.setEnabled(True)
            self._close_osia_btn.setEnabled(True)
            self._power_status_key = "settings.restart_error"
            self._restart_status.setText(i18n.t(self._power_status_key))
            self._restart_status.show()
            return

        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(0, app.quit)

    def _confirm_close_osia(self) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(i18n.t("settings.close_confirm_title"))
        box.setText(i18n.t("settings.close_confirm_text"))
        close_button = box.addButton(
            i18n.t("settings.close_button"), QMessageBox.ButtonRole.AcceptRole,
        )
        cancel_button = box.addButton(
            i18n.t("settings.close_cancel"), QMessageBox.ButtonRole.RejectRole,
        )
        box.setDefaultButton(cancel_button)
        box.setEscapeButton(cancel_button)
        box.exec()
        return box.clickedButton() is close_button

    def _on_close_osia_clicked(self) -> None:
        """Stop the owned mobile service, then quit Qt without a relaunch."""
        if self._restart_pending or self._shutdown_pending:
            return
        if not self._confirm_close_osia():
            return
        self._shutdown_pending = True
        self._restart_btn.setEnabled(False)
        self._close_osia_btn.setEnabled(False)
        self._power_status_key = "settings.close_pending"
        self._restart_status.setText(i18n.t(self._power_status_key))
        self._restart_status.show()

        def _stop_owned_server() -> None:
            try:
                stopped = bool(stop_service(STARTUP_SERVICES[0]))
            except Exception:
                stopped = False
            self._shutdown_finished.emit(stopped)

        threading.Thread(
            target=_stop_owned_server,
            name="osia-session-shutdown",
            daemon=True,
        ).start()

    @Slot(bool)
    def _on_shutdown_finished(self, stopped: bool) -> None:
        if not self._shutdown_pending:
            return
        if not stopped:
            self._shutdown_pending = False
            self._restart_btn.setEnabled(True)
            self._close_osia_btn.setEnabled(True)
            self._power_status_key = "settings.close_error"
            self._restart_status.setText(i18n.t(self._power_status_key))
            self._restart_status.show()
            return
        app = QApplication.instance()
        if app is not None:
            try:
                app.setProperty("osiaIntentionalShutdown", True)
            except Exception:
                pass
            QTimer.singleShot(0, app.quit)

    def _build_getting_started_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        layout = QVBoxLayout(wrap)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        self._guide_title = QLabel(i18n.t("settings.getting_started"))
        self._guide_title.setObjectName("sectionTitle")
        self._guide_title.setWordWrap(True)
        self._guide_sub = QLabel(i18n.t("settings.getting_started_sub"))
        self._guide_sub.setObjectName("sectionSub")
        self._guide_sub.setWordWrap(True)
        self._guide_desc = QLabel(i18n.t("settings.getting_started_desc"))
        self._guide_desc.setObjectName("sectionDesc")
        self._guide_desc.setWordWrap(True)
        self._guide_btn = QPushButton(i18n.t("settings.getting_started_button"))
        self._guide_btn.setObjectName("ghostBtn")
        self._guide_btn.setAccessibleName(self._guide_btn.text())
        self._guide_btn.clicked.connect(self.getting_started_requested.emit)
        layout.addWidget(self._guide_title)
        layout.addWidget(self._guide_sub)
        layout.addWidget(self._guide_desc)
        layout.addWidget(self._guide_btn)
        return wrap

    def _build_startup_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._startup_title = QLabel(i18n.t("settings.startup"))
        self._startup_title.setObjectName("sectionTitle")
        self._startup_title.setWordWrap(True)
        self._startup_sub = QLabel(i18n.t("settings.startup_sub"))
        self._startup_sub.setObjectName("sectionSub")
        self._startup_sub.setWordWrap(True)
        l.addWidget(self._startup_title)
        l.addWidget(self._startup_sub)
        self._startup_desc = QLabel(i18n.t("settings.startup_desc"))
        self._startup_desc.setObjectName("sectionDesc")
        self._startup_desc.setWordWrap(True)
        l.addWidget(self._startup_desc)

        # (unit, i18n key) — the label widget + key are tracked in
        # self._startup_labels so they re-translate on language change.
        self._startup_labels: list[tuple[QLabel, str]] = []
        rows = [(STARTUP_SERVICES[0], "settings.startup_mobile_server")]
        for unit, label_key in rows:
            row = QHBoxLayout()
            label = QLabel(i18n.t(label_key))
            label.setObjectName("startupLabel")
            label.setWordWrap(True)
            self._startup_labels.append((label, label_key))
            dot = QLabel()
            dot.setObjectName("statusDot")
            dot.setWordWrap(True)
            dot.setFixedSize(10, 10)
            dot.setProperty("state", "stopped")
            toggle = OsiaSwitch()
            toggle.stateChanged.connect(
                lambda _s, u=unit, t=toggle: self._on_startup_toggle_changed(u, t)
            )
            row.addWidget(label)
            row.addStretch()
            row.addWidget(dot)
            row.addWidget(toggle)
            l.addLayout(row)
            self._startup_rows.append((unit, dot, toggle))

        return wrap

    def _build_voice_section(self) -> QFrame:
        from osia.voice.tts import (
            OPENAI_VOICES, GEMINI_VOICES, PROVIDER_DEFAULT_VOICE,
        )
        self._openai_voices = list(OPENAI_VOICES)
        # Gemini prebuilt voices are multilingual (70+ languages), so they're
        # listed by name with no per-language split. Default is Kore.
        self._google_voices = [(v, v) for v in GEMINI_VOICES]
        self._provider_default_voice = dict(PROVIDER_DEFAULT_VOICE)

        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._voice_title = QLabel(i18n.t("settings.voice_providers"))
        self._voice_title.setObjectName("sectionTitle")
        self._voice_title.setWordWrap(True)
        self._voice_sub = QLabel(i18n.t("settings.voice_providers_sub"))
        self._voice_sub.setObjectName("sectionSub")
        self._voice_sub.setWordWrap(True)
        l.addWidget(self._voice_title)
        l.addWidget(self._voice_sub)
        self._voice_desc = QLabel(i18n.t("settings.voice_providers_desc"))
        self._voice_desc.setObjectName("sectionDesc")
        self._voice_desc.setWordWrap(True)
        l.addWidget(self._voice_desc)

        speech_row = QHBoxLayout()
        self._desktop_speech_label = QLabel(i18n.t("settings.desktop_speech_enabled"))
        self._desktop_speech_label.setObjectName("providerName")
        self._desktop_speech_label.setWordWrap(True)
        self._desktop_speech_toggle = OsiaSwitch()
        self._desktop_speech_toggle.setAccessibleName(self._desktop_speech_label.text())
        self._desktop_speech_toggle.stateChanged.connect(self._on_desktop_speech_changed)
        speech_row.addWidget(self._desktop_speech_label, 1)
        speech_row.addWidget(self._desktop_speech_toggle)
        l.addLayout(speech_row)
        self._desktop_speech_hint = QLabel(i18n.t("settings.desktop_speech_hint"))
        self._desktop_speech_hint.setObjectName("sectionDesc")
        self._desktop_speech_hint.setWordWrap(True)
        l.addWidget(self._desktop_speech_hint)

        # Active provider selector.
        prov_row = QHBoxLayout()
        self._voice_prov_label = QLabel(i18n.t("settings.active_provider"))
        self._voice_prov_label.setObjectName("fieldLabel")
        self._voice_prov_label.setMinimumWidth(96)
        self._voice_prov_label.setWordWrap(True)
        self._tts_provider_combo = QComboBox()
        self._tts_provider_combo.setObjectName("voiceCombo")
        for key, i18n_key in self._TTS_PROVIDERS:
            label = i18n.t(i18n_key) if i18n_key else self._TTS_PROVIDER_NAMES[key]
            self._tts_provider_combo.addItem(label, key)
        self._tts_provider_combo.currentIndexChanged.connect(
            self._on_tts_provider_changed
        )
        prov_row.addWidget(self._voice_prov_label)
        prov_row.addWidget(self._tts_provider_combo, 1)
        l.addLayout(prov_row)

        # Voice selector (hidden for the local/Kokoro provider).
        self._tts_voice_row = QWidget()
        voice_row = QHBoxLayout(self._tts_voice_row)
        voice_row.setContentsMargins(0, 0, 0, 0)
        self._voice_voice_label = QLabel(i18n.t("settings.voice"))
        self._voice_voice_label.setObjectName("fieldLabel")
        self._voice_voice_label.setMinimumWidth(96)
        self._voice_voice_label.setWordWrap(True)
        self._tts_voice_combo = QComboBox()
        self._tts_voice_combo.setObjectName("voiceCombo")
        self._tts_voice_combo.currentIndexChanged.connect(self._on_tts_voice_changed)
        voice_row.addWidget(self._voice_voice_label)
        voice_row.addWidget(self._tts_voice_combo, 1)
        l.addWidget(self._tts_voice_row)

        # Kokoro — local, free, keyless info row. Shown only when the local
        # provider is active (see _populate_voice_combo).
        self._kokoro_row = QFrame()
        self._kokoro_row.setObjectName("providerCard")
        kr = QVBoxLayout(self._kokoro_row)
        kr.setContentsMargins(12, 10, 12, 10)
        krh = QHBoxLayout()
        krh.setSpacing(8)
        kokoro_name = QLabel("Kokoro")
        kokoro_name.setObjectName("providerName")
        kokoro_name.setWordWrap(True)
        self._kokoro_tag = QLabel(i18n.t("tts.kokoro_desc"))
        self._kokoro_tag.setObjectName("providerSub")
        self._kokoro_tag.setWordWrap(True)
        krh.addWidget(kokoro_name)
        krh.addStretch()
        krh.addWidget(self._kokoro_tag)
        kr.addLayout(krh)
        l.addWidget(self._kokoro_row)

        # OpenAI / Google cloud TTS — reuse the AI provider key (same store),
        # so a key saved here also unlocks chat models and vice-versa. Only the
        # active provider's card is shown (see _populate_voice_combo).
        for provider in ("openai", "google"):
            card = _ProviderCard(provider)
            card.saved.connect(self._on_provider_saved)
            l.addWidget(card)
            self._tts_cards[provider] = card

        return wrap

    # ── Wake-word greeting response ────────────────────────────────────────
    # Local acoustic wake is opt-in; manual listening stays available.

    def _build_wake_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._wake_title = QLabel(i18n.t("settings.cat.wake"))
        self._wake_title.setObjectName("sectionTitle")
        self._wake_title.setWordWrap(True)
        self._wake_sub = QLabel(i18n.t("settings.wake_development"))
        self._wake_sub.setObjectName("sectionSub")
        self._wake_sub.setWordWrap(True)
        l.addWidget(self._wake_title)
        l.addWidget(self._wake_sub)
        self._wake_desc = QLabel(i18n.t("settings.wake_description"))
        self._wake_desc.setObjectName("sectionDesc")
        self._wake_desc.setWordWrap(True)
        l.addWidget(self._wake_desc)

        # Opt-in local wake. Unavailable audio/model assets leave manual voice
        # activation and the rest of the application usable.
        ww_row = QHBoxLayout()
        self._wake_word_label = QLabel(i18n.t("settings.wake_word_enabled"))
        self._wake_word_label.setObjectName("providerName")
        self._wake_word_label.setWordWrap(True)
        self._wake_word_toggle = OsiaSwitch()
        from osia.voice.wake import verifier_available
        self._wake_word_toggle.setEnabled(verifier_available())
        self._wake_word_toggle.setToolTip(
            i18n.t("settings.wake_word_enabled")
        )
        self._wake_word_toggle.stateChanged.connect(
            self._on_wake_word_enabled_changed
        )
        ww_row.addWidget(self._wake_word_label)
        ww_row.addStretch()
        ww_row.addWidget(self._wake_word_toggle)
        l.addLayout(ww_row)

        return wrap

    def _on_wake_word_enabled_changed(self, _state) -> None:
        if not self._wake_word_toggle.isEnabled():
            return
        enabled = self._wake_word_toggle.isChecked()
        set_setting("wake_word_enabled", enabled)
        self.wake_word_enabled_changed.emit(enabled)

    # ── Section 3: Whisper providers (speech-to-text) ──────────────────────

    def _build_stt_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._stt_title = QLabel(i18n.t("settings.whisper_providers"))
        self._stt_title.setObjectName("sectionTitle")
        self._stt_title.setWordWrap(True)
        self._stt_sub = QLabel(i18n.t("settings.whisper_providers_sub"))
        self._stt_sub.setObjectName("sectionSub")
        self._stt_sub.setWordWrap(True)
        l.addWidget(self._stt_title)
        l.addWidget(self._stt_sub)
        self._stt_desc = QLabel(i18n.t("settings.whisper_providers_desc"))
        self._stt_desc.setObjectName("sectionDesc")
        self._stt_desc.setWordWrap(True)
        l.addWidget(self._stt_desc)

        # Active provider selector: faster-whisper (local) or Groq Whisper.
        prov_row = QHBoxLayout()
        self._stt_prov_label = QLabel(i18n.t("settings.active_provider"))
        self._stt_prov_label.setObjectName("fieldLabel")
        self._stt_prov_label.setMinimumWidth(96)
        self._stt_prov_label.setWordWrap(True)
        self._stt_provider_combo = QComboBox()
        self._stt_provider_combo.setObjectName("voiceCombo")
        self._stt_provider_combo.addItem(i18n.t("stt.local_name"), "local")
        self._stt_provider_combo.addItem(i18n.t("stt.groq_name"), "groq")
        self._stt_provider_combo.currentIndexChanged.connect(
            self._on_stt_provider_changed
        )
        prov_row.addWidget(self._stt_prov_label)
        prov_row.addWidget(self._stt_provider_combo, 1)
        # Free-tier "!" badge — only meaningful for Groq; toggled with provider.
        self._stt_groq_badge = _InfoBadge("groq_freetier_info")
        prov_row.addWidget(self._stt_groq_badge)
        l.addLayout(prov_row)

        # Model sub-options (small/medium for local, large-v3* for Groq).
        model_row = QHBoxLayout()
        self._stt_model_label = QLabel(i18n.t("settings.model"))
        self._stt_model_label.setObjectName("fieldLabel")
        self._stt_model_label.setMinimumWidth(96)
        self._stt_model_label.setWordWrap(True)
        self._stt_model_combo = QComboBox()
        self._stt_model_combo.setObjectName("voiceCombo")
        self._stt_model_combo.currentIndexChanged.connect(
            self._on_stt_model_changed
        )
        model_row.addWidget(self._stt_model_label)
        model_row.addWidget(self._stt_model_combo, 1)
        l.addLayout(model_row)

        # Fallback provider selector — the engine OSIA uses if the primary STT
        # fails (error / no key / timeout). "None" disables fallback entirely.
        fb_row = QHBoxLayout()
        self._stt_fallback_label = QLabel(i18n.t("settings.fallback_provider"))
        self._stt_fallback_label.setObjectName("fieldLabel")
        self._stt_fallback_label.setMinimumWidth(96)
        self._stt_fallback_label.setWordWrap(True)
        self._stt_fallback_combo = QComboBox()
        self._stt_fallback_combo.setObjectName("voiceCombo")
        self._stt_fallback_combo.addItem(i18n.t("stt.local_name"), "local")
        self._stt_fallback_combo.addItem(i18n.t("stt.groq_name"), "groq")
        self._stt_fallback_combo.addItem(i18n.t("stt.fallback_none"), "none")
        self._stt_fallback_combo.currentIndexChanged.connect(
            self._on_stt_fallback_changed
        )
        fb_row.addWidget(self._stt_fallback_label)
        fb_row.addWidget(self._stt_fallback_combo, 1)
        l.addLayout(fb_row)

        # Fallback model sub-option — Groq model ids when the fallback is Groq,
        # local faster-whisper sizes when local. Wrapped in a widget so the
        # whole row can be hidden when the fallback is "None".
        self._stt_fallback_model_row = QWidget()
        fb_model_row = QHBoxLayout(self._stt_fallback_model_row)
        fb_model_row.setContentsMargins(0, 0, 0, 0)
        self._stt_fallback_model_label = QLabel(i18n.t("settings.model"))
        self._stt_fallback_model_label.setObjectName("fieldLabel")
        self._stt_fallback_model_label.setMinimumWidth(96)
        self._stt_fallback_model_label.setWordWrap(True)
        self._stt_fallback_model_combo = QComboBox()
        self._stt_fallback_model_combo.setObjectName("voiceCombo")
        self._stt_fallback_model_combo.currentIndexChanged.connect(
            self._on_stt_fallback_model_changed
        )
        fb_model_row.addWidget(self._stt_fallback_model_label)
        fb_model_row.addWidget(self._stt_fallback_model_combo, 1)
        l.addWidget(self._stt_fallback_model_row)

        # Hint that Groq STT reuses the Groq API key from Section 1.
        self._stt_groq_hint = QLabel(i18n.t("stt.groq_hint"))
        self._stt_groq_hint.setObjectName("providerSub")
        self._stt_groq_hint.setWordWrap(True)
        l.addWidget(self._stt_groq_hint)

        return wrap

    # ── Section 4: Live API (voice-to-voice) (Bloc 4) ──────────────────────
    # When enabled, OSIA streams audio to a provider's realtime/live endpoint
    # and bypasses local STT (Whisper) + TTS entirely (see osia.main.wake_mode
    # and osia.voice.live_api). The whole configuration body stays collapsed
    # until the master toggle is switched on. The API key is reused from the
    # matching AI provider card — no duplicate storage.

    def _build_liveapi_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._liveapi_title = QLabel(i18n.t("settings.liveapi"))
        self._liveapi_title.setObjectName("sectionTitle")
        self._liveapi_title.setWordWrap(True)
        self._liveapi_sub = QLabel(i18n.t("settings.liveapi_sub"))
        self._liveapi_sub.setObjectName("sectionSub")
        self._liveapi_sub.setWordWrap(True)
        l.addWidget(self._liveapi_title)
        l.addWidget(self._liveapi_sub)
        self._liveapi_desc = QLabel(i18n.t("settings.liveapi_desc"))
        self._liveapi_desc.setObjectName("sectionDesc")
        self._liveapi_desc.setWordWrap(True)
        l.addWidget(self._liveapi_desc)

        # Master toggle — the configuration body below stays hidden until ON.
        enable_row = QHBoxLayout()
        self._liveapi_enabled_label = QLabel(i18n.t("liveapi.enabled"))
        self._liveapi_enabled_label.setObjectName("providerName")
        self._liveapi_enabled_label.setWordWrap(True)
        self._liveapi_soon = QLabel(i18n.t("liveapi.coming_soon"))
        self._liveapi_soon.setObjectName("comingSoonPill")
        self._liveapi_soon.setWordWrap(True)
        self._liveapi_enabled_toggle = OsiaSwitch()
        self._liveapi_enabled_toggle.setEnabled(self._LIVEAPI_AVAILABLE)
        self._liveapi_enabled_toggle.stateChanged.connect(
            self._on_liveapi_enabled_changed
        )
        enable_row.addWidget(self._liveapi_enabled_label)
        enable_row.addSpacing(8)
        enable_row.addWidget(self._liveapi_soon)
        enable_row.addStretch()
        enable_row.addWidget(self._liveapi_enabled_toggle)
        l.addLayout(enable_row)

        # Collapsible body — shown only when Live API is enabled.
        self._liveapi_body = QWidget()
        body = QVBoxLayout(self._liveapi_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)

        # Provider selector (Google / OpenAI / Claude).
        prov_row = QHBoxLayout()
        self._liveapi_prov_label = QLabel(i18n.t("settings.active_provider"))
        self._liveapi_prov_label.setObjectName("fieldLabel")
        self._liveapi_prov_label.setMinimumWidth(96)
        self._liveapi_prov_label.setWordWrap(True)
        self._liveapi_provider_combo = QComboBox()
        self._liveapi_provider_combo.setObjectName("voiceCombo")
        self._liveapi_provider_combo.setEnabled(self._LIVEAPI_AVAILABLE)
        for key in self._LIVEAPI_PROVIDER_ORDER:
            self._liveapi_provider_combo.addItem(
                self._LIVEAPI_PROVIDER_NAMES[key], key
            )
        self._liveapi_provider_combo.currentIndexChanged.connect(
            self._on_liveapi_provider_changed
        )
        prov_row.addWidget(self._liveapi_prov_label)
        prov_row.addWidget(self._liveapi_provider_combo, 1)
        body.addLayout(prov_row)

        # Model selector (repopulated per provider).
        model_row = QHBoxLayout()
        self._liveapi_model_label = QLabel(i18n.t("settings.model"))
        self._liveapi_model_label.setObjectName("fieldLabel")
        self._liveapi_model_label.setMinimumWidth(96)
        self._liveapi_model_label.setWordWrap(True)
        self._liveapi_model_combo = QComboBox()
        self._liveapi_model_combo.setObjectName("voiceCombo")
        self._liveapi_model_combo.setEnabled(self._LIVEAPI_AVAILABLE)
        self._liveapi_model_combo.currentIndexChanged.connect(
            self._on_liveapi_model_changed
        )
        model_row.addWidget(self._liveapi_model_label)
        model_row.addWidget(self._liveapi_model_combo, 1)
        body.addLayout(model_row)

        # "Naviguer" → official live/realtime docs page for the active provider.
        docs_row = QHBoxLayout()
        docs_row.addStretch()
        self._liveapi_docs_btn = QPushButton(i18n.t("provider.browse"))
        self._liveapi_docs_btn.setObjectName("ghostBtn")
        self._liveapi_docs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._liveapi_docs_btn.setEnabled(self._LIVEAPI_AVAILABLE)
        self._liveapi_docs_btn.clicked.connect(self._on_liveapi_docs)
        docs_row.addWidget(self._liveapi_docs_btn)
        body.addLayout(docs_row)

        # API-key cards — one per provider, reusing the AI provider key store
        # (no duplicate storage). Only the active provider's card is shown.
        for key in self._LIVEAPI_PROVIDER_ORDER:
            card = _ProviderCard(self._LIVEAPI_KEY_PROVIDER[key])
            card.setEnabled(self._LIVEAPI_AVAILABLE)
            card.saved.connect(self._on_provider_saved)
            body.addWidget(card)
            self._liveapi_cards[key] = card

        # Violet info notice — STT (Whisper) + TTS are bypassed while active.
        self._liveapi_notice = QLabel(i18n.t("liveapi.notice"))
        self._liveapi_notice.setObjectName("liveApiNotice")
        self._liveapi_notice.setWordWrap(True)
        body.addWidget(self._liveapi_notice)

        self._liveapi_body.setEnabled(self._LIVEAPI_AVAILABLE)
        self._liveapi_sub.setEnabled(self._LIVEAPI_AVAILABLE)
        self._liveapi_desc.setEnabled(self._LIVEAPI_AVAILABLE)
        self._liveapi_enabled_label.setEnabled(self._LIVEAPI_AVAILABLE)
        l.addWidget(self._liveapi_body)
        return wrap

    def _populate_liveapi_provider(self, provider: str, model: str | None) -> None:
        """Fill the model combo for *provider* and reveal only its key card."""
        combo = self._liveapi_model_combo
        combo.blockSignals(True)
        combo.clear()
        for label, value in self._LIVEAPI_MODELS.get(provider, ()):
            combo.addItem(label, value)
        # Preserve a stored model that isn't in the predefined list so it isn't
        # silently dropped when the panel is reopened.
        if model and not any(combo.itemData(i) == model for i in range(combo.count())):
            combo.insertItem(0, model, model)
        if model:
            for i in range(combo.count()):
                if combo.itemData(i) == model:
                    combo.setCurrentIndex(i)
                    break
        combo.blockSignals(False)
        for live_provider, card in self._liveapi_cards.items():
            card.setVisible(live_provider == provider)

    def _apply_liveapi_visibility(self) -> None:
        self._liveapi_body.setVisible(
            self._LIVEAPI_AVAILABLE and self._liveapi_enabled_toggle.isChecked()
        )

    def _on_liveapi_enabled_changed(self, _state) -> None:
        if not self._LIVEAPI_AVAILABLE:
            self._liveapi_enabled_toggle.blockSignals(True)
            self._liveapi_enabled_toggle.setChecked(False)
            self._liveapi_enabled_toggle.blockSignals(False)
            self._apply_liveapi_visibility()
            return
        set_setting("liveapi_enabled", self._liveapi_enabled_toggle.isChecked())
        self._apply_liveapi_visibility()

    def _on_liveapi_provider_changed(self, _idx: int) -> None:
        provider = self._liveapi_provider_combo.currentData()
        if not provider:
            return
        set_setting("liveapi_provider", provider)
        # Switching provider invalidates the old model id — fall back to the
        # new provider's first model and persist it.
        models = self._LIVEAPI_MODELS.get(provider, ())
        default_model = models[0][1] if models else None
        set_setting("liveapi_model", default_model)
        self._populate_liveapi_provider(provider, default_model)

    def _on_liveapi_model_changed(self, _idx: int) -> None:
        model = self._liveapi_model_combo.currentData()
        if model:
            set_setting("liveapi_model", model)

    def _on_liveapi_docs(self) -> None:
        provider = self._liveapi_provider_combo.currentData()
        url = self._LIVEAPI_DOCS_URLS.get(provider)
        if url:
            try:
                webbrowser.open(url)
            except Exception:
                pass

    # ── AI Task Hierarchy (Bloc 3) ──────────────────────────────────────────
    # Two ordered "provider:model" fallback chains (heavy / medium). The value
    # lists in ``self._hier_values`` are the source of truth; the editable row
    # widgets are a rendering of them. Reordering moves the existing rows.

    def _build_ai_hierarchy_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._hier_title = QLabel(i18n.t("settings.ai_hierarchy"))
        self._hier_title.setObjectName("sectionTitle")
        self._hier_title.setWordWrap(True)
        self._hier_sub = QLabel(i18n.t("settings.ai_hierarchy_sub"))
        self._hier_sub.setObjectName("sectionSub")
        self._hier_sub.setWordWrap(True)
        l.addWidget(self._hier_title)
        l.addWidget(self._hier_sub)
        self._hier_desc = QLabel(i18n.t("settings.ai_hierarchy_desc"))
        self._hier_desc.setObjectName("sectionDesc")
        self._hier_desc.setWordWrap(True)
        l.addWidget(self._hier_desc)

        # Per-category editor state.
        self._hier_values = {"heavy": [], "medium": []}
        self._hier_hosts = {}        # cat -> QVBoxLayout holding the rows
        self._hier_rows = {"heavy": [], "medium": []}   # cat -> [QComboBox]
        self._hier_motion = {}
        self._hier_labels = {}       # cat -> header QLabel (for retranslate)
        self._hier_sublabels = {}    # cat -> hint QLabel
        self._hier_add_btns = {}     # cat -> "add" QPushButton

        self._build_hier_subsection(
            l, "heavy", "settings.hierarchy_heavy", "settings.hierarchy_heavy_sub")
        self._build_hier_subsection(
            l, "medium", "settings.hierarchy_medium", "settings.hierarchy_medium_sub")

        self._hier_save_notice = QLabel(i18n.t("hierarchy.save_failed"))
        self._hier_save_notice.setObjectName("hierarchySaveNotice")
        self._hier_save_notice.setWordWrap(True)
        self._hier_save_notice.hide()
        l.addWidget(self._hier_save_notice)

        # Master switch (bottom of the section): when OFF, OSIA ignores the
        # chains above and always uses the manually selected model. The chain
        # editors stay visible either way so they can be configured regardless.
        enable_row = QHBoxLayout()
        self._hier_enabled_label = QLabel(i18n.t("hierarchy.enabled"))
        self._hier_enabled_label.setObjectName("providerName")
        self._hier_enabled_label.setWordWrap(True)
        self._hier_enabled_toggle = OsiaSwitch()
        self._hier_enabled_toggle.stateChanged.connect(self._on_hier_enabled_changed)
        enable_row.addWidget(self._hier_enabled_label)
        enable_row.addStretch()
        enable_row.addWidget(self._hier_enabled_toggle)
        l.addLayout(enable_row)

        return wrap

    def _build_hier_subsection(self, parent_layout, cat, label_key, sub_key) -> None:
        header = QLabel(i18n.t(label_key))
        header.setObjectName("providerName")
        header.setWordWrap(True)
        parent_layout.addWidget(header)

        sub = QLabel(i18n.t(sub_key))
        sub.setObjectName("sectionSub")
        sub.setWordWrap(True)
        parent_layout.addWidget(sub)

        host_wrap = QWidget()
        host = QVBoxLayout(host_wrap)
        host.setContentsMargins(0, 0, 0, 0)
        host.setSpacing(6)
        self._hier_hosts[cat] = host
        self._hier_motion[cat] = QParallelAnimationGroup(self)
        self._hier_motion[cat].finished.connect(lambda: self._layout_hierarchy_rows(cat))
        parent_layout.addWidget(host_wrap)

        add_btn = QPushButton("＋ " + i18n.t("settings.hierarchy_add"))
        add_btn.setObjectName("primaryBtn")
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_btn.clicked.connect(lambda _=False, c=cat: self._on_hier_add(c))
        parent_layout.addWidget(add_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self._hier_labels[cat] = header
        self._hier_sublabels[cat] = sub
        self._hier_add_btns[cat] = add_btn

    def _hier_model_choices(self) -> list:
        from osia.task_router import available_hierarchy_models

        account_status = self._chatgpt_last_status or {}
        account_models = (account_status.get("models") or []) if (
            account_status.get("connected") and account_status.get("available")
        ) else []
        return sorted(
            ((f"{entry['provider_display_name']} · {entry['model_display_name']}", entry["stable_key"])
             for entry in available_hierarchy_models(account_models)),
            key=lambda choice: choice[0].casefold(),
        )

    def _render_hier_category(self, cat: str) -> None:
        host = self._hier_hosts.get(cat)
        if host is None:
            return
        animation = self._hier_motion[cat]
        animation.stop()
        animation.clear()
        while host.count():
            item = host.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self._hier_rows[cat] = []

        values = self._hier_values.get(cat, [])
        if not values:
            empty = QLabel(i18n.t("settings.hierarchy_empty"))
            empty.setObjectName("providerSub")
            empty.setWordWrap(True)
            host.addWidget(empty)
            return
        choices = self._hier_model_choices()
        for value in values:
            host.addWidget(self._build_hier_row(cat, value, choices))
        self._sync_hierarchy_actions(cat)

    def _build_hier_row(self, cat: str, value: str, choices: list) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)

        combo = QComboBox()
        combo.setObjectName("voiceCombo")
        _cap_combo_width(combo)   # WOR-48 P3 — created at runtime, cap it here
        self._guard_settings_wheel(combo)
        # Preserve a stored model whose provider is no longer configured by
        # showing its raw "provider:model" value so the chain isn't silently
        # dropped when the user opens settings.
        if value and not any(v == value for _, v in choices):
            combo.addItem(value, value)
        for label, v in choices:
            combo.addItem(label, v)
        combo.blockSignals(True)
        if value:
            for i in range(combo.count()):
                if combo.itemData(i) == value:
                    combo.setCurrentIndex(i)
                    break
        combo.blockSignals(False)
        combo.currentIndexChanged.connect(
            lambda _i, c=cat: self._on_hier_row_changed(c)
        )
        h.addWidget(combo, 1)
        self._hier_rows[cat].append(combo)

        for kind, delta in (("up", -1), ("down", 1), ("remove", 0)):
            button = _HierarchyAction(kind)
            button.clicked.connect(lambda _checked=False, d=delta: self._on_hier_action(cat, combo, d))
            h.addWidget(button)
        return row

    def _on_hier_action(self, cat: str, combo: QComboBox, delta: int) -> None:
        rows = self._hier_rows[cat]
        if combo not in rows:
            return
        index = rows.index(combo)
        if delta:
            self._on_hier_move(cat, index, delta)
        else:
            self._on_hier_remove(cat, index)

    def _layout_hierarchy_rows(self, cat: str) -> None:
        host = self._hier_hosts[cat]
        host.invalidate()
        host.activate()

    def _sync_hierarchy_actions(self, cat: str) -> None:
        rows = self._hier_rows[cat]
        for index, combo in enumerate(rows):
            for button in combo.parentWidget().findChildren(_HierarchyAction):
                if button.kind == "up":
                    button.setEnabled(index > 0)
                elif button.kind == "down":
                    button.setEnabled(index + 1 < len(rows))

    def _save_hierarchy_setting(self, key: str, value) -> bool:
        try:
            set_setting(key, value)
        except OSError as exc:
            print(f"[SETTINGS] {key} save failed: {type(exc).__name__}")
            self._hier_save_notice.show()
            return False
        self._hier_save_notice.hide()
        return True

    def _persist_hierarchy(self, cat: str, values: list[str]) -> bool:
        updated = {**self._hier_values, cat: values}
        if not self._save_hierarchy_setting("ai_hierarchy", updated):
            return False
        self._hier_values = updated
        return True

    def _on_hier_add(self, cat: str) -> None:
        choices = self._hier_model_choices()
        if not choices:
            # No configured provider to pick from — don't seed a dead empty row.
            return
        if self._persist_hierarchy(cat, [*self._hier_values[cat], choices[0][1]]):
            self._render_hier_category(cat)

    def _on_hier_remove(self, cat: str, index: int) -> None:
        values = list(self._hier_values[cat])
        if 0 <= index < len(values):
            values.pop(index)
            if self._persist_hierarchy(cat, values):
                self._render_hier_category(cat)

    def _on_hier_move(self, cat: str, index: int, delta: int) -> None:
        values = list(self._hier_values[cat])
        target = index + delta
        if not (0 <= index < len(values) and 0 <= target < len(values)):
            return
        values[index], values[target] = values[target], values[index]
        if not self._persist_hierarchy(cat, values):
            return

        rows = self._hier_rows[cat]
        host = self._hier_hosts[cat]
        animation = self._hier_motion[cat]
        animation.stop()
        animation.clear()
        start_positions = {combo.parentWidget(): combo.parentWidget().pos() for combo in rows}
        rows[index], rows[target] = rows[target], rows[index]
        for i in (index, target):
            host.removeWidget(rows[i].parentWidget())
        for i in sorted((index, target)):
            host.insertWidget(i, rows[i].parentWidget())
        self._layout_hierarchy_rows(cat)
        self._sync_hierarchy_actions(cat)
        if not host.parentWidget().isVisible() or reduced_motion_requested(self):
            return
        for row, start in start_positions.items():
            end = row.pos()
            if start == end:
                continue
            slide = QPropertyAnimation(row, b"pos")
            slide.setDuration(MOTION.page_ms)
            slide.setEasingCurve(QEasingCurve.Type.OutCubic)
            slide.setStartValue(start)
            slide.setEndValue(end)
            animation.addAnimation(slide)
        animation.start()

    def _on_hier_row_changed(self, cat: str) -> None:
        # Re-read the chain straight from the current row order so a selection
        # change stays consistent with any pending reorder.
        values = [
            c.currentData() for c in self._hier_rows.get(cat, []) if c.currentData()
        ]
        if not self._persist_hierarchy(cat, values):
            self._render_hier_category(cat)

    def _on_hier_enabled_changed(self, _state) -> None:
        checked = self._hier_enabled_toggle.isChecked()
        if not self._save_hierarchy_setting("ai_hierarchy_enabled", checked):
            blocked = self._hier_enabled_toggle.blockSignals(True)
            self._hier_enabled_toggle.setChecked(not checked)
            self._hier_enabled_toggle.blockSignals(blocked)

    # ── Scheduled Tasks / Cron (Bloc 5) ─────────────────────────────────────
    # A dynamic list of cron jobs mirroring the AI-hierarchy editor: the list
    # ``self._cron_jobs`` is the source of truth and every add / remove / edit
    # rewrites ``cron_jobs`` in settings.json. Each job is
    # ``{"task": str, "schedule": str, "enabled": bool}`` where ``schedule`` is
    # the canonical string parsed by osia.cron ("every N minutes|hours|days" or
    # "at HH:MM").

    _CRON_MODES = ("minutes", "hours", "days", "daily", "days_at")
    _CRON_MODE_KEYS = {
        "minutes": "cron.every_minutes",
        "hours": "cron.every_hours",
        "days": "cron.every_days",
        "daily": "cron.daily_at",
        "days_at": "cron.every_days_at",
    }

    def _build_cron_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._cron_title = QLabel(i18n.t("settings.cron"))
        self._cron_title.setObjectName("sectionTitle")
        self._cron_title.setWordWrap(True)
        self._cron_sub = QLabel(i18n.t("settings.cron_sub"))
        self._cron_sub.setObjectName("sectionSub")
        self._cron_sub.setWordWrap(True)
        l.addWidget(self._cron_title)
        l.addWidget(self._cron_sub)
        self._cron_sub.setToolTip(i18n.t("settings.cron_desc"))

        # Source-of-truth job list + the layout its row widgets render into.
        self._cron_jobs: list[dict] = []
        self._cron_jobs_revision = ""
        self._cron_watch = QFileSystemWatcher(self)
        self._cron_refresh = QTimer(self)
        self._cron_refresh.setSingleShot(True)
        self._cron_refresh.setInterval(80)
        self._cron_refresh.timeout.connect(self._refresh_cron_snapshot)
        self._cron_watch.fileChanged.connect(lambda _: self._cron_refresh.start())
        self._cron_watch.directoryChanged.connect(lambda _: self._cron_refresh.start())
        self._cron_status_rows = []
        self._cron_choices = []
        self._cron_model_combos = []
        host_wrap = QWidget()
        self._cron_host = QVBoxLayout(host_wrap)
        self._cron_host.setContentsMargins(0, 0, 0, 0)
        self._cron_host.setSpacing(8)
        l.addWidget(host_wrap)

        self._cron_add_btn = QPushButton("＋ " + i18n.t("cron.add"))
        self._cron_add_btn.setObjectName("primaryBtn")
        self._cron_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cron_add_btn.clicked.connect(self._on_cron_add)
        l.addWidget(self._cron_add_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._cron_error = QLabel("")
        self._cron_error.setObjectName("settingsError")
        self._cron_error.setTextFormat(Qt.TextFormat.PlainText)
        self._cron_error.setWordWrap(True)
        self._cron_error.hide()
        l.addWidget(self._cron_error)
        return wrap

    def _watch_cron_settings(self) -> None:
        """Track the canonical file only while the scheduled editor is visible."""
        if not hasattr(self, "_cron_watch"):
            return
        watch = self._cron_watch
        paths = watch.files() + watch.directories()
        if paths:
            watch.removePaths(paths)
        self._cron_refresh.stop()
        if self._cron_host.parentWidget().isVisible():
            self._cron_refresh.start()

    def _refresh_cron_snapshot(self) -> None:
        from osia import config, scheduled_tasks

        if not self._cron_host.parentWidget().isVisible():
            return
        # settings.json is atomically replaced, so re-arm a dropped watch.
        path = Path(config.SETTINGS_FILE)
        watch = self._cron_watch
        if path.is_file():
            if watch.directories():
                watch.removePaths(watch.directories())
            if not watch.files():
                watch.addPath(str(path))
        elif path.parent.is_dir() and not watch.directories():
            watch.addPath(str(path.parent))
        jobs = config.get_setting("cron_jobs", [])
        if not isinstance(jobs, list):
            return
        jobs = [job for job in jobs if isinstance(job, dict)]
        revision = scheduled_tasks.cron_jobs_revision(jobs)
        if revision != self._cron_jobs_revision:
            # Do not destroy a draft while the user is typing. The existing
            # compare-and-set on Save will settle any concurrent edit.
            if scheduled_tasks.cron_jobs_revision(self._cron_jobs) != self._cron_jobs_revision:
                return
            self._cron_jobs, self._cron_jobs_revision = jobs, revision
            self._render_cron()
        else:
            self._show_cron_statuses(jobs)

    def _show_cron_statuses(self, jobs: list[dict]) -> None:
        from osia.scheduled_tasks import task_run_summary

        for job, (status, due, stop) in zip(jobs, self._cron_status_rows):
            summary = task_run_summary(job)
            active = summary.get("active_occurrence_id")
            stopping = summary.get("cancel_requested") is True
            outcome = summary.get("last_status")
            if active:
                outcome = "stopping" if stopping else "running"
            elif outcome == "completed_unverified":
                outcome = "outcome_unknown"
            elif outcome == "hard_safety_block":
                outcome = "blocked_verified"
            text = i18n.t(f"cron.{outcome}") if outcome else ""
            if text and summary.get("last_run_at"):
                text += " · " + self._cron_display_time(summary["last_run_at"])
            tone = {
                "success_verified": "success", "failed": "error",
                "blocked_verified": "error", "outcome_unknown": "warning",
                "running": "active", "stopping": "active",
            }.get(outcome, "")
            if status.property("tone") != tone:
                status.setProperty("tone", tone)
                status.style().unpolish(status)
                status.style().polish(status)
            status.setText(text)
            status.setVisible(bool(text))
            upcoming = summary.get("next_start_at")
            due.setText(
                f"{i18n.t('cron.due')} · {self._cron_display_time(upcoming)}" if upcoming else ""
            )
            due.setVisible(bool(upcoming))
            stop.setProperty("taskId", job.get("id"))
            stop.setProperty("occurrenceId", active)
            stop.setEnabled(not stopping)
            stop.setVisible(bool(active))
        self._schedule_settings_detail_extent()

    @staticmethod
    def _cron_display_time(value: str) -> str:
        dt = datetime.fromisoformat(value)
        lang = i18n.get_language()
        fmt = {"en": "%m/%d/%Y", "de": "%d.%m.%Y", "zh": "%Y/%m/%d", "ja": "%Y/%m/%d"}
        return dt.strftime(fmt.get(lang, "%d/%m/%Y")) + " " + timefmt.format_time(dt)

    def _stop_cron_run(self, button: QPushButton) -> None:
        from osia import scheduled_tasks

        task_id = button.property("taskId")
        occurrence = button.property("pressedOccurrence")
        if not task_id or not occurrence or occurrence != button.property("occurrenceId"):
            return
        try:
            result = scheduled_tasks.cancel_scheduled_occurrence(task_id, occurrence)
        except OSError:
            self._set_cron_error(i18n.t("cron.not_saved"))
            return
        if not result.get("ok"):
            self._set_cron_error(i18n.t("cron.conflict"))
        self._refresh_cron_snapshot()

    def _render_cron(self) -> None:
        # Snapshot conversation titles once per render so each row's pill can
        # resolve its linked conversation id without re-reading the disk store.
        try:
            self._cron_conv_titles = {
                c.get("id"): c.get("title")
                for c in conversations.list_conversations()
            }
        except Exception:
            self._cron_conv_titles = {}
        host = self._cron_host
        self._cron_status_rows = []
        self._cron_model_combos = []
        while host.count():
            item = host.takeAt(0)
            w = item.widget()
            if w is not None:
                # Discarded inputs must not save through focus-loss signals
                # after a conflicting snapshot has replaced their rows.
                for control in w.findChildren(QWidget):
                    control.blockSignals(True)
                w.hide()
                w.deleteLater()
        if not self._cron_jobs:
            empty = QLabel(i18n.t("cron.empty"))
            empty.setObjectName("providerSub")
            empty.setWordWrap(True)
            host.addWidget(empty)
            return
        self._cron_choices = self._cron_model_choices()
        for idx, job in enumerate(self._cron_jobs):
            host.addWidget(self._build_cron_row(idx, job))
        self._show_cron_statuses(self._cron_jobs)

    def _build_cron_row(self, index: int, job: dict) -> QWidget:
        row = QFrame()
        row.setObjectName("providerCard")
        v = QVBoxLayout(row)
        v.setContentsMargins(12, 12, 12, 12)
        v.setSpacing(8)

        # Keep the instruction readable even on the narrow Settings pane.
        top = QHBoxLayout()
        top.setSpacing(6)
        name = str(job.get("title") or "").strip()
        if name == str(job.get("task") or "")[:80] or (not job.get("task") and name == "Scheduled task"):
            name = ""
        title_input = QLineEdit(name)
        title_input.setObjectName("cronTitle")
        title_input.setCursorPosition(0)
        title_input.setPlaceholderText(i18n.t("cron.title"))
        title_input.setAccessibleName(i18n.t("cron.title"))
        title_input.textChanged.connect(
            lambda txt, i=index: self._on_cron_field(i, "title", txt, persist=False)
        )
        title_input.editingFinished.connect(self._persist_cron)
        task_input = QLineEdit(job.get("task", ""))
        task_input.setObjectName("keyInput")
        task_input.setCursorPosition(0)
        task_input.setAccessibleName(i18n.t("cron.task_placeholder"))
        task_input.setPlaceholderText(i18n.t("cron.task_placeholder"))
        task_input.textChanged.connect(
            lambda txt, i=index: self._on_cron_field(i, "task", txt, persist=False)
        )
        task_input.editingFinished.connect(self._persist_cron)
        target = self._cron_pill_text(job.get("conversation_id"))
        bubble = QPushButton(target.replace("&", "&&") + "  ›")
        bubble.setObjectName("cronLink")
        bubble.setAccessibleName(f"{i18n.t('cron.conversation')} · {target}")
        bubble.setCursor(Qt.CursorShape.PointingHandCursor)
        bubble.setToolTip(i18n.t("cron.conversation"))
        bubble.clicked.connect(
            lambda _=False, i=index, b=bubble: self._on_cron_pick_conversation(i, b)
        )
        enable = OsiaSwitch()
        enable.setAccessibleName(i18n.t("cron.enabled"))
        enable.setToolTip(i18n.t("cron.enabled"))
        enable.setChecked(bool(job.get("enabled", False)))
        enable.stateChanged.connect(
            lambda _s, i=index, c=enable: self._on_cron_field(i, "enabled", c.isChecked())
        )
        rm = QPushButton("✕")
        rm.setObjectName("convDel")
        rm.setAccessibleName(i18n.t("cron.remove"))
        rm.setToolTip(i18n.t("cron.remove"))
        rm.setFixedSize(28, 28)
        rm.setCursor(Qt.CursorShape.PointingHandCursor)
        rm.clicked.connect(lambda _=False, i=index: self._on_cron_remove(i))
        top.addWidget(title_input, 1)
        top.addWidget(enable)
        top.addWidget(rm)
        v.addLayout(top)
        v.addWidget(task_input)

        # Row B — schedule type (Repeat / Once) + its inputs. "Repeat" keeps the
        # recurring mode + value editor; "Once" swaps in a date + time picker.
        mode, value = self._parse_cron_schedule(job.get("schedule", ""))
        is_once = (mode == "once")
        bottom = QHBoxLayout()
        bottom.setSpacing(6)

        type_combo = QComboBox()
        type_combo.setObjectName("cronSchedule")
        type_combo.setAccessibleName(i18n.t("settings.cron"))
        self._guard_settings_wheel(type_combo)
        type_combo.addItem(i18n.t("cron.type_repeat"), "repeat")
        type_combo.addItem(i18n.t("cron.type_once"), "once")
        type_combo.setCurrentIndex(1 if is_once else 0)
        type_combo.currentIndexChanged.connect(
            lambda _i, idx=index, tc=type_combo: self._on_cron_type_changed(idx, tc)
        )
        bottom.addWidget(type_combo)

        if is_once:
            date_str, time_str = self._once_fields_from_iso(value)
            date_input = QLineEdit(date_str)
            date_input.setObjectName("keyInput")
            date_input.setAccessibleName(i18n.t("cron.once_date_placeholder"))
            date_input.setFixedWidth(110)
            date_input.setPlaceholderText(i18n.t("cron.once_date_placeholder"))
            time_input = QLineEdit(time_str)
            time_input.setObjectName("keyInput")
            time_input.setAccessibleName(i18n.t("cron.interval"))
            time_input.setFixedWidth(90)
            time_input.setPlaceholderText(
                "2:30 PM" if timefmt.use_12h() else "14:30")
            for fld in (date_input, time_input):
                fld.textChanged.connect(
                    lambda _t, idx=index, di=date_input, ti=time_input:
                        self._on_cron_once_changed(idx, di, ti, persist=False)
                )
                fld.editingFinished.connect(self._persist_cron)
            bottom.addWidget(date_input)
            bottom.addWidget(time_input)
            bottom.addStretch()
        else:
            mode_combo = QComboBox()
            mode_combo.setObjectName("cronSchedule")
            mode_combo.setAccessibleName(i18n.t("cron.edit_schedule"))
            self._guard_settings_wheel(mode_combo)
            for m in self._CRON_MODES:
                mode_combo.addItem(i18n.t(self._CRON_MODE_KEYS[m]), m)
            for i in range(mode_combo.count()):
                if mode_combo.itemData(i) == mode:
                    mode_combo.setCurrentIndex(i)
                    break
            value_input = QLineEdit(value)
            value_input.setAccessibleName(i18n.t("cron.interval"))
            if mode == "days_at":
                value_input.setToolTip(i18n.t("cron.input_days_at"))
            value_input.setObjectName("keyInput")
            value_input.setFixedWidth(90)
            value_input.setPlaceholderText(
                self._cron_value_placeholder(mode))
            mode_combo.currentIndexChanged.connect(
                lambda _i, idx=index, mc=mode_combo, vi=value_input:
                    self._on_cron_schedule_changed(idx, mc, vi)
            )
            value_input.textChanged.connect(
                lambda _t, idx=index, mc=mode_combo, vi=value_input:
                    self._on_cron_schedule_changed(idx, mc, vi, persist=False)
            )
            value_input.editingFinished.connect(self._persist_cron)
            bottom.addWidget(mode_combo, 1)
            bottom.addWidget(value_input)
        v.addLayout(bottom)

        window_row = QHBoxLayout()
        window_row.setSpacing(6)
        window = job.get("run_window")
        window = window if isinstance(window, dict) else {}
        limit_hours = OsiaSwitch()
        limit_hours.setAccessibleName(i18n.t("cron.run_window"))
        limit_hours.setChecked(bool(window))
        limit_hours.setToolTip(i18n.t("cron.run_window_help"))
        start_time = QTime.fromString(str(window.get("start") or ""), "HH:mm")
        end_time = QTime.fromString(str(window.get("end") or ""), "HH:mm")
        # The layout is still detached when visibility is set below. Give
        # these controls a parent now so Qt never shows them as windows.
        start = QTimeEdit(start_time if start_time.isValid() else QTime(9, 0), row)
        end = QTimeEdit(end_time if end_time.isValid() else QTime(18, 0), row)
        separator = QLabel("–", row)
        window_label = QLabel(i18n.t("cron.run_window"))
        window_label.setObjectName("fieldLabel")
        window_label.setWordWrap(True)
        window_label.setToolTip(i18n.t("cron.run_window_help"))
        window_row.addWidget(window_label, 1)
        window_row.addWidget(limit_hours)
        for time_field, label_key in ((start, "cron.run_window_start"), (end, "cron.run_window_end")):
            time_field.setObjectName("cronTime")
            time_field.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            time_field.setAlignment(Qt.AlignmentFlag.AlignCenter)
            time_field.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            time_field.installEventFilter(self)
            time_field.setDisplayFormat("h:mm AP" if timefmt.use_12h() else "HH:mm")
            time_field.setAccessibleName(i18n.t(label_key))
            time_field.setToolTip(i18n.t(label_key))
            time_field.setKeyboardTracking(False)
        for widget in (start, separator, end):
            widget.setVisible(limit_hours.isChecked())
            window_row.addWidget(widget)
        v.addLayout(window_row)

        def save_window() -> None:
            limited = limit_hours.isChecked()
            for widget in (start, separator, end):
                widget.setVisible(limited)
            value = {
                "start": start.time().toString("HH:mm"),
                "end": end.time().toString("HH:mm"),
            }
            self._on_cron_field(index, "run_window", value if limited else None)

        limit_hours.toggled.connect(save_window)
        start.timeChanged.connect(save_window)
        end.timeChanged.connect(save_window)

        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        model_label = QLabel(i18n.t("settings.model"))
        model_label.setObjectName("fieldLabel")
        model_label.setMinimumWidth(64)
        model_combo = QComboBox()
        model_combo.setAccessibleName(i18n.t("settings.model"))
        self._cron_model_combos.append(model_combo)
        model_combo.setObjectName("voiceCombo")
        self._guard_settings_wheel(model_combo)
        _cap_combo_width(model_combo)
        self._populate_cron_model_combo(model_combo, job.get("model"))
        model_combo.currentIndexChanged.connect(
            lambda _i, idx=index, combo=model_combo:
                self._on_cron_model_changed(idx, combo)
        )
        model_row.addWidget(model_label)
        model_row.addWidget(model_combo, 1)
        v.addLayout(model_row)

        link_row = QHBoxLayout()
        link_row.setSpacing(6)
        link_label = QLabel(i18n.t("cron.conversation"))
        link_label.setObjectName("fieldLabel")
        label_width = max(link_label.sizeHint().width() + 10, model_label.sizeHint().width() + 10, 86)
        model_label.setFixedWidth(label_width)
        link_label.setFixedWidth(label_width)
        link_row.addWidget(link_label)
        link_row.addWidget(bubble, 1)
        v.addLayout(link_row)

        footer = QHBoxLayout()
        details = QVBoxLayout()
        details.setSpacing(3)
        status = QLabel()
        due = QLabel()
        for label in (status, due):
            label.setObjectName("providerSub")
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            details.addWidget(label)
        status.setObjectName("cronStatus")
        stop = QPushButton(i18n.t("cron.stop_short"))
        stop.setAccessibleName(i18n.t("cron.stop"))
        stop.setToolTip(i18n.t("cron.stop"))
        stop.setObjectName("cronStop")
        stop.pressed.connect(
            lambda b=stop: b.setProperty("pressedOccurrence", b.property("occurrenceId"))
        )
        stop.clicked.connect(lambda _=False, b=stop: self._stop_cron_run(b))
        self._cron_status_rows.append((status, due, stop))
        footer.addLayout(details, 1)
        footer.addWidget(stop)
        v.insertLayout(2, footer)
        return row

    def _refresh_cron_models(self) -> None:
        """Refresh model choices without interrupting an in-progress edit."""
        if not self._cron_model_combos:
            return
        choices = self._cron_model_choices()
        if choices == self._cron_choices:
            return
        self._cron_choices = choices
        for job, combo in zip(self._cron_jobs, self._cron_model_combos):
            blocked = combo.blockSignals(True)
            try:
                self._populate_cron_model_combo(combo, job.get("model"))
            finally:
                combo.blockSignals(blocked)

    def _cron_model_choices(self) -> list[tuple[str, dict]]:
        try:
            models = get_all_models(
                remote_models=getattr(self, "_remote_models", [])
            )
        except Exception:
            models = []
        try:
            keys = load_api_keys()
        except Exception:
            keys = {}
        inventory = build_model_inventory(
            list(models), configured_api_providers(keys), self._chatgpt_last_status,
        )
        out = [
            (
                f"{item['provider_display_name']} · {item['model_display_name']}",
                {"provider": item["provider_id"], "id": item["model_id"],
                 "label": item["model_display_name"]},
            )
            for item in inventory if item["available"]
        ]
        out.sort(key=lambda item: item[0].casefold())
        return out

    def _cron_model_metadata_from_id(
        self,
        model_id: str | None,
        *,
        provider: str | None = None,
        label: str | None = None,
    ) -> dict | None:
        model_id = str(model_id or "").strip()
        if not model_id:
            return None
        provider = str(provider or "").strip()
        for _display, meta in self._cron_choices:
            if meta.get("id") == model_id and (not provider or meta.get("provider") == provider):
                return dict(meta)
        if not provider:
            try:
                provider = provider_for_model_cached(model_id)
            except Exception:
                provider = ""
        return {
            "provider": provider or "ollama",
            "id": model_id,
            "label": str(label or model_id).strip() or model_id,
        }

    def _cron_current_model_metadata(self) -> dict | None:
        try:
            settings = load_settings()
            selected = (settings.get("selected_model") or "").strip()
            provider = settings.get("selected_model_provider")
        except Exception:
            return None
        return self._cron_model_metadata_from_id(selected, provider=provider)

    def _populate_cron_model_combo(self, combo: QComboBox, model: object) -> None:
        combo.clear()
        combo.addItem(i18n.t("cron.model_default"), None)
        selected_idx = 0
        selected_id = ""
        selected_provider = ""
        if isinstance(model, dict):
            selected_id = str(model.get("id") or model.get("model") or "").strip()
            selected_provider = str(model.get("provider") or "").strip()
        for label, meta in self._cron_choices:
            combo.addItem(label, meta)
            if (
                selected_id
                and meta.get("id") == selected_id
                and (not selected_provider or meta.get("provider") == selected_provider)
            ):
                selected_idx = combo.count() - 1
        if selected_id and selected_idx == 0:
            meta = self._cron_model_metadata_from_id(
                selected_id,
                provider=selected_provider,
                label=str(model.get("label") or selected_id) if isinstance(model, dict) else selected_id,
            )
            provider_label = PROVIDERS.get(meta.get("provider"), {}).get(
                "name", meta.get("provider")
            )
            combo.addItem(f"{provider_label} · {meta.get('label')}", meta)
            selected_idx = combo.count() - 1
        combo.setCurrentIndex(selected_idx)

    def _on_cron_model_changed(self, index: int, combo: QComboBox) -> None:
        if not (0 <= index < len(self._cron_jobs)):
            return
        meta = combo.currentData()
        if isinstance(meta, dict):
            self._cron_jobs[index]["model"] = dict(meta)
        else:
            self._cron_jobs[index]["model"] = None
        self._persist_cron()

    @staticmethod
    def _valid_cron_model(model: object) -> bool:
        if model in (None, ""):
            return True
        if not isinstance(model, dict):
            return False
        return bool(str(model.get("id") or model.get("model") or "").strip())

    @staticmethod
    def _parse_cron_schedule(schedule: str) -> tuple[str, str]:
        """Split a canonical schedule string into ``(mode, value)`` for the UI.

        For one-shot jobs ``mode`` is ``"once"`` and ``value`` is the ISO
        ``YYYY-MM-DDTHH:MM`` string (split into date + time fields by the row
        builder). Recurring jobs return their interval/daily mode as before.
        """
        schedule = schedule or ""
        try:
            from osia.cron import parse_schedule
            spec = parse_schedule(schedule)
        except Exception:
            spec = None
        if spec is not None and spec["kind"] == "once":
            dt = spec["dt"]
            return ("once",
                    f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"
                    f"T{dt.hour:02d}:{dt.minute:02d}")
        if spec is None:
            # Unparseable: keep a half-typed one-shot on the "Once" tab so the
            # user can finish entering it; otherwise default to the interval tab.
            if schedule.strip().lower().startswith("once:"):
                return ("once", "")
            return ("minutes", "")
        if spec["kind"] == "daily":
            return ("daily", timefmt.format_hm(spec["hour"], spec["minute"]))
        if spec["kind"] == "day_interval_at":
            return (
                "days_at",
                f"{spec['days']} @ {timefmt.format_hm(spec['hour'], spec['minute'])}",
            )
        secs = spec["seconds"]
        if secs % 86400 == 0:
            return ("days", str(secs // 86400))
        if secs % 3600 == 0:
            return ("hours", str(secs // 3600))
        return ("minutes", str(secs // 60))

    @staticmethod
    def _once_fields_from_iso(iso: str) -> tuple[str, str]:
        """Split an ISO ``YYYY-MM-DDTHH:MM`` into ``(DD/MM/YYYY, time)`` for the
        date + time inputs. The time respects the 12h/24h setting. A partial /
        empty ISO yields empty fields."""
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$", iso or "")
        if not m:
            return ("", "")
        y, mo, d, h, mi = (int(g) for g in m.groups())
        return (f"{d:02d}/{mo:02d}/{y:04d}", timefmt.format_hm(h, mi))

    @staticmethod
    def _parse_time_display(text: str) -> tuple[int, int] | None:
        """Parse a ``HH:MM`` (24h) or ``H:MM AM/PM`` (12h) string into a 24-hour
        ``(hour, minute)`` pair, or ``None`` when it isn't a valid time."""
        s = (text or "").strip().lower()
        m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", s)
        if m:
            return (int(m.group(1)), int(m.group(2)))
        m = re.match(r"^(1[0-2]|0?[1-9]):([0-5]\d)\s*(am|pm)$", s)
        if m:
            hour = int(m.group(1)) % 12
            if m.group(3) == "pm":
                hour += 12
            return (hour, int(m.group(2)))
        return None

    @classmethod
    def _compose_once_schedule(cls, date_str: str, time_str: str) -> str:
        """Build a canonical ``once:YYYY-MM-DDTHH:MM`` string from the date
        (DD/MM/YYYY) and time fields. Incomplete/invalid input yields a bare
        ``"once:"`` that the scheduler ignores until it's corrected, while still
        keeping the row on the "Once" tab."""
        dm = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*$", date_str or "")
        hm = cls._parse_time_display(time_str)
        if not dm or hm is None:
            return "once:"
        day, month, year = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
        hour, minute = hm
        try:
            datetime(year, month, day, hour, minute)  # reject impossible dates
        except ValueError:
            return "once:"
        return f"once:{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}"

    @staticmethod
    def _cron_value_placeholder(mode: str) -> str:
        if mode == "daily":
            return "2:30 PM" if timefmt.use_12h() else "14:30"
        if mode == "days_at":
            return "3 @ 2:30 PM" if timefmt.use_12h() else "3 @ 20:00"
        return "5"

    @classmethod
    def _compose_cron_schedule(cls, mode: str, value: str) -> str:
        """Build the canonical schedule string from the UI ``(mode, value)``."""
        value = (value or "").strip()
        if mode == "daily":
            return f"at {value}"
        if mode == "days_at":
            m = re.fullmatch(r"(\d+)\s*(?:@|at|a|à)?\s*(.+?)", value, re.IGNORECASE)
            if not m:
                return "every days at"
            hm = cls._parse_time_display(m.group(2))
            if hm is None:
                return "every days at"
            hour, minute = hm
            return f"every {int(m.group(1))} days at {hour:02d}:{minute:02d}"
        unit = mode if mode in ("minutes", "hours", "days") else "minutes"
        return f"every {value} {unit}"

    def _on_cron_field(self, index: int, field: str, value, persist: bool = True) -> None:
        if 0 <= index < len(self._cron_jobs):
            job = self._cron_jobs[index]
            old_task = str(job.get("task") or "")
            if field == "task" and (
                job.get("title") == old_task[:80] or (not old_task and job.get("title") == "Scheduled task")
            ):
                job["title"] = ""
            job[field] = value
            if persist:
                self._persist_cron()

    def _on_cron_schedule_changed(self, index: int, mode_combo: QComboBox,
                                  value_input: QLineEdit, persist: bool = True) -> None:
        mode = mode_combo.currentData() or "minutes"
        value_input.setPlaceholderText(self._cron_value_placeholder(mode))
        value_input.setToolTip(i18n.t("cron.input_days_at") if mode == "days_at" else "")
        if persist:
            from osia.cron import parse_schedule

            if not parse_schedule(self._compose_cron_schedule(mode, value_input.text())):
                # Changing units should always leave a readable, valid field.
                value_input.setText(self._cron_value_placeholder(mode))
        if 0 <= index < len(self._cron_jobs):
            self._cron_jobs[index]["schedule"] = self._compose_cron_schedule(
                mode, value_input.text()
            )
            if persist:
                self._persist_cron()

    def _on_cron_type_changed(self, index: int, type_combo: QComboBox) -> None:
        """Switch a job between a recurring schedule and a single run. Seeds a
        sensible default (top of the next hour for "Once", every 30 min for
        "Repeat") and re-renders so the matching inputs appear."""
        if not (0 <= index < len(self._cron_jobs)):
            return
        typ = type_combo.currentData() or "repeat"
        if typ == "once":
            dt = (datetime.now() + timedelta(hours=1)).replace(
                minute=0, second=0, microsecond=0)
            self._cron_jobs[index]["schedule"] = (
                f"once:{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"
                f"T{dt.hour:02d}:{dt.minute:02d}")
        else:
            self._cron_jobs[index]["schedule"] = "every 30 minutes"
        self._persist_cron()
        self._render_cron()

    def _on_cron_once_changed(self, index: int, date_input: QLineEdit,
                              time_input: QLineEdit, persist: bool = True) -> None:
        if 0 <= index < len(self._cron_jobs):
            self._cron_jobs[index]["schedule"] = self._compose_once_schedule(
                date_input.text(), time_input.text()
            )
            if persist:
                self._persist_cron()

    def _on_cron_add(self) -> None:
        job = {"task": "", "schedule": "every 30 minutes", "enabled": False,
               "conversation_id": None}
        model_meta = self._cron_current_model_metadata()
        if model_meta:
            job["model"] = model_meta
        self._cron_jobs.append(
            job
        )
        self._persist_cron()
        self._render_cron()

    def _on_cron_remove(self, index: int) -> None:
        if 0 <= index < len(self._cron_jobs):
            self._cron_jobs.pop(index)
            self._persist_cron()
            self._render_cron()

    def _cron_pill_text(self, conv_id) -> str:
        """Short pill label for a cron row's linked conversation: the
        (truncated) title, or "None" when unset or the conversation is gone."""
        if not conv_id:
            return i18n.t("cron.conversation_none")
        title = (getattr(self, "_cron_conv_titles", {}) or {}).get(conv_id)
        if not title:
            return i18n.t("cron.conversation_none")
        if len(title) > 18:
            title = title[:17].rstrip() + "…"
        return title

    def _on_cron_pick_conversation(self, index: int, anchor=None) -> None:
        if not (0 <= index < len(self._cron_jobs)):
            return
        current = self._cron_jobs[index].get("conversation_id")
        dlg = _CronConversationDialog(self, current, anchor=anchor)
        # exec() returns truthy only when a row was chosen (accept); Esc/cancel
        # leaves the link unchanged.
        if dlg.exec():
            self._cron_jobs[index]["conversation_id"] = dlg.result_id
            self._persist_cron()
            self._render_cron()

    def _set_cron_error(self, message: str | None) -> None:
        label = getattr(self, "_cron_error", None)
        if label is None:
            return
        text = (message or "").strip()
        label.setText(text)
        label.setVisible(bool(text))

    def _persist_cron(self) -> None:
        from osia import scheduled_tasks
        from osia.cron import parse_run_window, parse_schedule

        clean = []
        for job in self._cron_jobs:
            if not parse_schedule(job.get("schedule")):
                self._set_cron_error(i18n.t("cron.invalid"))
                return
            try:
                parse_run_window(job.get("run_window"))
            except ValueError:
                self._set_cron_error(i18n.t("cron.run_window_invalid"))
                return
            if not self._valid_cron_model(job.get("model")):
                self._set_cron_error(i18n.t("cron.model_invalid"))
                return
            entry = dict(job)
            entry.update({
                "task": (job.get("task") or "").strip(),
                "title": (job.get("title") or "").strip(),
                "schedule": (job.get("schedule") or "").strip(),
                "enabled": bool(job.get("enabled", False)),
                "conversation_id": job.get("conversation_id") or None,
            })
            clean.append(entry)
        result = scheduled_tasks.replace_scheduled_tasks_from_settings(
            clean,
            source_default="settings",
            expected_cron_jobs_revision=self._cron_jobs_revision,
        )
        if result.get("ok"):
            self._cron_jobs = result.get("jobs", clean)
            self._cron_jobs_revision = result["cron_jobs_revision"]
            self._set_cron_error(None)
            self._show_cron_statuses(self._cron_jobs)
        elif result.get("code") == scheduled_tasks.ERROR_SETTINGS_CONFLICT:
            self._cron_jobs = result["jobs"]
            self._cron_jobs_revision = result["cron_jobs_revision"]
            self._set_cron_error(i18n.t("cron.conflict"))
            self._render_cron()
        else:
            self._set_cron_error(i18n.t("cron.not_saved"))
            print(f"[CRON] settings write rejected: {result.get('code')}")

    # ── Heartbeat / system monitoring (Bloc 5) ──────────────────────────────
    # Master toggle + collapsible body: an interval field and one row per
    # monitored metric (CPU / RAM / disk / network). Everything writes straight
    # through to ``heartbeat_*`` in settings.json so the background monitor
    # (osia.heartbeat) picks the changes up on its next cycle.

    _HB_METRICS = (
        # (name, label_key, hint_key, has_threshold)
        ("cpu", "heartbeat.check_cpu", "heartbeat.hint_usage", True),
        ("ram", "heartbeat.check_ram", "heartbeat.hint_usage", True),
        ("disk", "heartbeat.check_disk", "heartbeat.hint_disk", True),
        ("network", "heartbeat.check_network", "heartbeat.hint_network", False),
    )
    _HB_DEFAULT_THRESHOLDS = {"cpu": 80, "ram": 90, "disk": 10}

    def _build_heartbeat_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._hb_title = QLabel(i18n.t("settings.heartbeat"))
        self._hb_title.setObjectName("sectionTitle")
        self._hb_title.setWordWrap(True)
        self._hb_sub = QLabel(i18n.t("settings.heartbeat_sub"))
        self._hb_sub.setObjectName("sectionSub")
        self._hb_sub.setWordWrap(True)
        l.addWidget(self._hb_title)
        l.addWidget(self._hb_sub)
        self._hb_desc = QLabel(i18n.t("settings.heartbeat_desc"))
        self._hb_desc.setObjectName("sectionDesc")
        self._hb_desc.setWordWrap(True)
        l.addWidget(self._hb_desc)

        # Master toggle — the body below stays hidden until ON.
        enable_row = QHBoxLayout()
        self._hb_enabled_label = QLabel(i18n.t("heartbeat.enabled"))
        self._hb_enabled_label.setObjectName("providerName")
        self._hb_enabled_label.setWordWrap(True)
        self._hb_enabled_toggle = OsiaSwitch()
        self._hb_enabled_toggle.stateChanged.connect(self._on_hb_enabled_changed)
        enable_row.addWidget(self._hb_enabled_label)
        enable_row.addStretch()
        enable_row.addWidget(self._hb_enabled_toggle)
        l.addLayout(enable_row)

        self._hb_body = QWidget()
        body = QVBoxLayout(self._hb_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)

        # Sampling interval (minutes).
        interval_row = QHBoxLayout()
        self._hb_interval_label = QLabel(i18n.t("heartbeat.interval"))
        self._hb_interval_label.setObjectName("fieldLabel")
        self._hb_interval_label.setWordWrap(True)
        self._hb_interval_input = QLineEdit()
        self._hb_interval_input.setObjectName("keyInput")
        self._hb_interval_input.setFixedWidth(70)
        self._hb_interval_input.editingFinished.connect(self._on_hb_interval_changed)
        interval_row.addWidget(self._hb_interval_label)
        interval_row.addStretch()
        interval_row.addWidget(self._hb_interval_input)
        body.addLayout(interval_row)

        # Per-metric rows.
        self._hb_check_toggles: dict[str, OsiaSwitch] = {}
        self._hb_threshold_inputs: dict[str, QLineEdit] = {}
        self._hb_metric_labels: dict[str, QLabel] = {}
        self._hb_metric_hints: dict[str, QLabel] = {}
        for name, label_key, hint_key, has_threshold in self._HB_METRICS:
            body.addWidget(
                self._build_hb_metric_row(name, label_key, hint_key, has_threshold)
            )

        l.addWidget(self._hb_body)
        return wrap

    def _build_hb_metric_row(self, name: str, label_key: str, hint_key: str,
                             has_threshold: bool) -> QWidget:
        row = QFrame()
        row.setObjectName("providerCard")
        v = QVBoxLayout(row)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(6)
        toggle = OsiaSwitch()
        toggle.stateChanged.connect(self._persist_heartbeat_checks)
        label = QLabel(i18n.t(label_key))
        label.setObjectName("providerName")
        label.setWordWrap(True)
        top.addWidget(toggle)
        top.addWidget(label)
        top.addStretch()
        if has_threshold:
            thr = QLineEdit()
            thr.setObjectName("keyInput")
            thr.setFixedWidth(56)
            thr.editingFinished.connect(self._persist_heartbeat_checks)
            pct = QLabel("%")
            pct.setObjectName("providerSub")
            pct.setWordWrap(True)
            top.addWidget(thr)
            top.addWidget(pct)
            self._hb_threshold_inputs[name] = thr
        v.addLayout(top)

        hint = QLabel(i18n.t(hint_key))
        hint.setObjectName("sectionSub")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self._hb_check_toggles[name] = toggle
        self._hb_metric_labels[name] = label
        self._hb_metric_hints[name] = hint
        return row

    def _apply_heartbeat_visibility(self) -> None:
        self._hb_body.setVisible(self._hb_enabled_toggle.isChecked())

    def _on_hb_enabled_changed(self, _state) -> None:
        set_setting("heartbeat_enabled", self._hb_enabled_toggle.isChecked())
        self._apply_heartbeat_visibility()

    def _on_hb_interval_changed(self) -> None:
        try:
            minutes = max(1, int(float(self._hb_interval_input.text().strip())))
        except (TypeError, ValueError):
            minutes = 5
        self._hb_interval_input.blockSignals(True)
        self._hb_interval_input.setText(str(minutes))
        self._hb_interval_input.blockSignals(False)
        set_setting("heartbeat_interval_minutes", minutes)

    def _persist_heartbeat_checks(self) -> None:
        checks = {}
        for name, toggle in self._hb_check_toggles.items():
            entry = {"enabled": bool(toggle.isChecked())}
            thr = self._hb_threshold_inputs.get(name)
            if thr is not None:
                try:
                    entry["threshold"] = max(0, min(100, int(float(thr.text().strip()))))
                except (TypeError, ValueError):
                    entry["threshold"] = self._HB_DEFAULT_THRESHOLDS.get(name, 0)
            checks[name] = entry
        set_setting("heartbeat_checks", checks)

    # Local Memory (WOR-89)

    def _build_memory_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._memory_entries: list[dict] = []
        self._memory_revision = None
        self._memory_loading = False
        self._memory_load_again = False
        self._memory_limit = self._MEMORY_PAGE_SIZE
        self._memory_ready.connect(self._apply_memory_snapshot)
        self._memory_watch = QFileSystemWatcher(self)
        self._memory_refresh = QTimer(self)
        self._memory_refresh.setSingleShot(True)
        self._memory_refresh.setInterval(90)
        self._memory_refresh.timeout.connect(self._refresh_memory_entries)
        self._memory_watch.fileChanged.connect(lambda _: self._memory_refresh.start())
        self._memory_watch.directoryChanged.connect(lambda _: self._memory_refresh.start())

        header = QHBoxLayout()
        self._memory_title = QLabel(i18n.t("settings.memory_sub"))
        self._memory_title.setObjectName("sectionTitle")
        self._memory_title.setWordWrap(True)
        header.addWidget(self._memory_title, 1)
        self._memory_add_btn = QPushButton(i18n.t("settings.memory.add"))
        self._memory_add_btn.setObjectName("primaryBtn")
        self._memory_add_btn.clicked.connect(lambda: self._on_memory_edit({}, self._memory_add_btn))
        header.addWidget(self._memory_add_btn)
        l.addLayout(header)
        self._memory_desc = QLabel(i18n.t("settings.memory_desc"))
        self._memory_desc.setObjectName("sectionDesc")
        self._memory_desc.setWordWrap(True)
        l.addWidget(self._memory_desc)

        self._memory_search = QLineEdit()
        self._memory_search.setObjectName("keyInput")
        self._memory_search.setClearButtonEnabled(True)
        self._memory_search.setPlaceholderText(i18n.t("settings.memory.search"))
        self._memory_search.setAccessibleName(self._memory_search.placeholderText())
        self._memory_search.textChanged.connect(self._filter_memory_entries)
        l.addWidget(self._memory_search)

        actions = QHBoxLayout()
        self._memory_refresh_btn = QPushButton(i18n.t("settings.memory_refresh"))
        self._memory_refresh_btn.setObjectName("ghostBtn")
        self._memory_refresh_btn.clicked.connect(self._refresh_memory_entries)
        self._memory_clear_btn = QPushButton(i18n.t("settings.memory_clear_all"))
        self._memory_clear_btn.setObjectName("memoryDangerAction")
        self._memory_clear_btn.setEnabled(False)
        self._memory_clear_btn.clicked.connect(self._on_memory_clear_all)
        actions.addWidget(self._memory_refresh_btn)
        actions.addStretch()
        actions.addWidget(self._memory_clear_btn)
        l.addLayout(actions)

        self._memory_status = QLabel("")
        self._memory_status.setTextFormat(Qt.TextFormat.PlainText)
        self._memory_status.setObjectName("providerSub")
        self._memory_status.setWordWrap(True)
        self._memory_status.hide()
        l.addWidget(self._memory_status)
        host = QWidget()
        self._memory_entries_host = QVBoxLayout(host)
        self._memory_entries_host.setContentsMargins(0, 0, 0, 0)
        self._memory_entries_host.setSpacing(8)
        l.addWidget(host)
        self._memory_more = QPushButton(i18n.t("settings.memory.more"))
        self._memory_more.setObjectName("ghostBtn")
        self._memory_more.hide()
        self._memory_more.clicked.connect(self._show_more_memories)
        l.addWidget(self._memory_more)
        for button in (self._memory_add_btn, self._memory_clear_btn,
                       self._memory_more, self._memory_refresh_btn):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        return wrap

    _MEMORY_PAGE_SIZE = 16

    def _watch_memory(self) -> None:
        """Observe the atomic file only while the user is looking at it."""
        if not hasattr(self, "_memory_watch"):
            return
        watcher = self._memory_watch
        paths = watcher.files() + watcher.directories()
        if paths:
            watcher.removePaths(paths)
        self._memory_refresh.stop()
        if self._memory_search.isVisible():
            self._refresh_memory_entries()

    def _memory_message(self, message: str) -> None:
        self._memory_status.setText(message)
        self._memory_status.setVisible(bool(message))

    def _clear_memory_rows(self) -> None:
        while self._memory_entries_host.count():
            item = self._memory_entries_host.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    @staticmethod
    def _memory_value_preview(entry: dict, limit: int = 160) -> str:
        value = entry.get("value") if isinstance(entry.get("value"), dict) else {}
        data = value.get("data", "")
        if isinstance(data, list) and all(isinstance(item, str) for item in data):
            text = "  ›  ".join(data)
        elif isinstance(data, (dict, list)):
            text = json.dumps(data, ensure_ascii=False, sort_keys=True)
        else:
            text = str(data)
        text = " ".join(text.split())
        if len(text) > limit:
            text = text[: limit - 1].rstrip() + "…"
        return text

    @staticmethod
    def _memory_sort_key(entry: dict) -> tuple[str, str, str]:
        return (
            max(str(entry.get("last_used_at") or ""), str(entry.get("updated_at") or "")),
            str(entry.get("updated_at") or ""),
            str(entry.get("created_at") or ""),
        )

    @classmethod
    def _memory_entries_for_display(cls, store=None) -> list[dict]:
        entries = (store or MemoryStore()).list_entries()
        return sorted(entries, key=cls._memory_sort_key, reverse=True)

    def _refresh_memory_entries(self) -> None:
        if not hasattr(self, "_memory_search") or not self._memory_search.isVisible():
            return
        if self._memory_loading:
            self._memory_load_again = True
            return
        self._memory_loading = True
        self._memory_refresh.stop()
        self._memory_refresh_btn.setEnabled(False)
        if self._memory_revision is None:
            self._memory_message(i18n.t("settings.memory.loading"))
        # Re-arm after an atomic replacement or first creation.
        store = default_memory_store()
        watcher = self._memory_watch
        path = store.path if store.path.is_file() else store.path.parent
        paths = watcher.files() + watcher.directories()
        if str(path) not in paths:
            if paths:
                watcher.removePaths(paths)
            watcher.addPath(str(path))

        def read():
            try:
                snapshot = store.export_snapshot()
                snapshot["entries"].sort(key=_SettingsPanel._memory_sort_key, reverse=True)
            except Exception:
                snapshot = None
            try:
                self._memory_ready.emit(snapshot)
            except RuntimeError:
                pass  # The settings panel closed while the read was in flight.

        QThreadPool.globalInstance().start(read)

    @Slot(object)
    def _apply_memory_snapshot(self, snapshot) -> None:
        self._memory_loading = False
        self._memory_refresh_btn.setEnabled(True)
        repeat, self._memory_load_again = self._memory_load_again, False
        if not self._memory_search.isVisible():
            return
        if snapshot is None:
            self._memory_message(i18n.t("settings.memory.load_failed"))
            self._memory_clear_btn.setEnabled(False)
            self._memory_revision = None
        elif self._memory_revision != snapshot["updated_at"]:
            if self._memory_revision is None:
                self._memory_message("")
            self._memory_revision = snapshot["updated_at"]
            self._memory_entries = snapshot["entries"]
            self._render_memory_entries()
        if repeat:
            self._memory_refresh.start()

    def _filter_memory_entries(self) -> None:
        self._memory_limit = self._MEMORY_PAGE_SIZE
        self._render_memory_entries()

    def _show_more_memories(self) -> None:
        self._memory_limit += self._MEMORY_PAGE_SIZE
        self._render_memory_entries(append=True)

    def _render_memory_entries(self, *, append: bool = False) -> None:
        if not append:
            self._clear_memory_rows()
        query = self._memory_search.text().strip().casefold()
        entries = self._memory_entries
        if query:
            entries = [
                e for e in entries if any(
                    query in str(e.get(field, "")).casefold()
                    for field in ("title", "key", "tags")
                ) or query in str(e["value"]["data"]).casefold()
            ]
        count = len(entries)
        total = len(self._memory_entries)
        label = f"{count}/{total}" if query else str(total)
        self._memory_title.setText(f"{i18n.t('settings.memory_sub')}  ·  {label}")
        self._memory_clear_btn.setEnabled(bool(total and not query and self._memory_revision))
        self._memory_more.setVisible(count > self._memory_limit)
        if not entries and self._memory_revision:
            empty = QLabel(i18n.t("settings.memory.no_match" if query else "settings.memory_empty"))
            empty.setObjectName("providerSub")
            empty.setWordWrap(True)
            self._memory_entries_host.addWidget(empty)
        start = self._memory_entries_host.count() if append else 0
        self._memory_clock_12h = timefmt.use_12h()
        for entry in entries[start:self._memory_limit]:
            self._memory_entries_host.addWidget(self._build_memory_row(entry))
        self._schedule_settings_detail_extent()

    def _build_memory_row(self, entry: dict) -> QFrame:
        row = QFrame()
        row.setObjectName("providerCard")
        outer = QVBoxLayout(row)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(6)

        top = QHBoxLayout()
        title = QLabel(str(entry.get("title") or entry.get("key") or "Memory"))
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setObjectName("providerName")
        title.setWordWrap(True)
        top.addWidget(title, 1)

        edit_btn = QPushButton(i18n.t("settings.memory_edit"))
        edit_btn.setObjectName("ghostBtn")
        edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_btn.clicked.connect(
            lambda _=False, e=entry, b=edit_btn: self._on_memory_edit(e, b)
        )
        delete_btn = QPushButton(i18n.t("settings.memory_delete"))
        delete_btn.setObjectName("memoryDangerAction")
        delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        delete_btn.clicked.connect(
            lambda _=False, e=entry, b=delete_btn: self._on_memory_delete(e, b)
        )
        top.addWidget(edit_btn)
        top.addWidget(delete_btn)
        outer.addLayout(top)

        edit_btn.setAccessibleName(f"{edit_btn.text()} · {title.text()}")
        delete_btn.setAccessibleName(f"{delete_btn.text()} · {title.text()}")
        meta_bits = [i18n.t(f"settings.memory.{entry['type']}")]
        stamp = max(entry.get("last_used_at") or "", entry.get("updated_at") or "")
        try:
            display_time = _format_time(stamp, clock_12h=self._memory_clock_12h)
            if display_time:
                meta_bits.append(display_time)
            if entry.get("expires_at"):
                expiry = datetime.fromisoformat(entry["expires_at"].replace("Z", "+00:00"))
                if expiry.astimezone() <= datetime.now().astimezone():
                    meta_bits.append(i18n.t("settings.memory.expired"))
        except (ValueError, OverflowError, OSError):
            pass
        meta = QLabel(" · ".join(meta_bits))
        meta.setTextFormat(Qt.TextFormat.PlainText)
        meta.setObjectName("providerSub")
        meta.setWordWrap(True)
        outer.addWidget(meta)

        preview = QLabel(self._memory_value_preview(entry))
        preview.setTextFormat(Qt.TextFormat.PlainText)
        preview.setObjectName("sectionSub")
        preview.setWordWrap(True)
        outer.addWidget(preview)
        return row

    def _on_memory_edit(self, entry: dict, anchor=None) -> None:
        dialog = _MemoryEditDialog(self, entry, anchor=anchor)
        if dialog.exec():
            self._memory_message(i18n.t("settings.memory_saved"))
            self._refresh_memory_entries()

    def _on_memory_delete(self, entry: dict, anchor=None) -> None:
        dialog = _MemoryConfirmDialog(
            self, "settings.memory_delete_title", "settings.memory_delete_confirm",
            "settings.memory_delete", anchor=anchor,
        )
        if not dialog.exec():
            return
        try:
            if not default_memory_store().delete_entry(
                entry["id"], expected_updated_at=entry["updated_at"]
            ):
                raise MemoryConflictError()
            self._memory_message(i18n.t("settings.memory_deleted"))
        except MemoryConflictError:
            self._memory_message(i18n.t("settings.memory.conflict"))
        except Exception:
            self._memory_message(i18n.t("settings.memory_delete_failed"))
        self._refresh_memory_entries()

    def _on_memory_clear_all(self) -> None:
        revision = self._memory_revision
        if not revision or self._memory_search.text().strip():
            return
        dialog = _MemoryClearDialog(self, anchor=self._memory_clear_btn)
        if not dialog.exec():
            return
        try:
            default_memory_store().clear(expected_updated_at=revision)
            self._memory_message(i18n.t("settings.memory_cleared"))
        except MemoryConflictError:
            self._memory_message(i18n.t("settings.memory.conflict"))
        except Exception:
            self._memory_message(i18n.t("settings.memory_save_failed", error=""))
        self._refresh_memory_entries()

    # ── MCP / Connectors (WOR-44 Phase 3) ───────────────────────────────────
    # A preconfigured catalog of popular MCP servers (one-tap Connect) plus any
    # user-added custom servers, surfaced through a single connector DROPDOWN
    # (mirrors the AI/voice provider selectors): pick a connector and only THAT
    # one's panel renders below — a live status pill and a Connect/Disconnect
    # toggle. Connecting drives osia.mcp.get_manager() on a BACKGROUND thread
    # (connect() blocks until the handshake completes), so the UI never freezes;
    # a QTimer polls the manager's in-memory status snapshot to flip the visible
    # pill. Non-secret config persists to the ``mcp_servers`` setting; tokens go
    # to the gitignored api_keys.json via set_mcp_token (never to settings.json,
    # never logged). OAuth servers (and transports the manager does not yet
    # support) appear in the dropdown but their panel is disabled until a later
    # phase.

    # Catalog entry: id (mcp__<id>__ namespace — no "__"), display name, short
    # descriptor key, transport, command/args (stdio) or url (http), auth_type,
    # token_env (env var the token is injected into for stdio token servers;
    # remote token servers leave it None and use an in-memory Bearer header),
    # needs_dir (a stdio server needing an allowed-directory arg — the mechanism
    # is retained for custom servers though no catalog entry uses it: Filesystem
    # was removed because it duplicates OSIA's native file_read/bash tools).
    # NOTE: Brave Search and Filesystem are intentionally ABSENT from this
    # catalog — each duplicates a native OSIA capability (Brave Search → native
    # web browsing via Playwright/read_page; Filesystem → native file_read/bash
    # tools), so exposing them as MCP connectors would only add a redundant path.
    # The MCP core stays fully capable; this is purely a curated-catalog choice
    # (a user can still add either as a custom stdio server via "+ Add custom").
    _MCP_CATALOG = [
        {"id": "github", "name": "GitHub", "desc_key": "mcp.desc.github",
         # WOR-99: remote GitHub MCP endpoint documented in Linear WOR-99; PAT
         # rides the existing api_keys.json mcp:github -> Bearer header path.
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://api.githubcopilot.com/mcp/",
         "auth_type": "token", "token_env": None,
         "needs_dir": False},
        {"id": "slack", "name": "Slack", "desc_key": "mcp.desc.slack",
         # WOR-99: official Slack remote MCP endpoint. Slack does not support
         # DCR, so users provide their own Slack app OAuth client id/secret; both
         # are stored in gitignored oauth_tokens.json, never settings.json.
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.slack.com/mcp", "auth_type": "oauth",
         "token_env": None, "needs_dir": False, "oauth_no_dcr": True,
         "oauth_scopes": (
             "search:read.public search:read.private search:read.mpim "
             "search:read.im search:read.files search:read.users chat:write "
             "channels:history groups:history mpim:history im:history "
             "canvases:read canvases:write users:read users:read.email "
             "reactions:write reactions:read emoji:read files:read "
             "channels:write groups:write im:write mpim:write channels:read "
             "groups:read mpim:read"
         ),
         "oauth_token_endpoint_auth_method": "client_secret_post",
         "oauth_issuer": "https://slack.com",
         "oauth_authorization_endpoint": "https://slack.com/oauth/v2_user/authorize",
         "oauth_token_endpoint": "https://slack.com/api/oauth.v2.user.access",
         "oauth_client_id_label_key": "mcp.lbl_client_id_slack",
         "oauth_client_id_ph_key": "mcp.ph_client_id_slack",
         "oauth_client_secret_label_key": "mcp.lbl_client_secret_slack",
         "oauth_client_secret_ph_key": "mcp.ph_client_secret_slack"},
        {"id": "notion", "name": "Notion", "desc_key": "mcp.desc.notion",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.notion.com/mcp", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        {"id": "linear", "name": "Linear", "desc_key": "mcp.desc.linear",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.linear.app/mcp", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        # WOR-100: Google Drive, plus the hidden legacy Gmail MCP fallback, use a
        # PRE-REGISTERED OAuth client (model B, per-user) — their MCP servers do
        # NOT support DCR (no registration_endpoint;
        # POST /register → 400). The user pastes a Google "Desktop app" client_id,
        # stored in the gitignored oauth_tokens.json, NEVER mcp_servers; the SDK then
        # skips DCR (see osia.mcp_client.oauth.build_oauth_provider /
        # _seed_static_client_info).
        #
        # ENABLED in WOR-100 Phase 2 (BETA, PC-only loopback; mobile/tunnel later).
        # Phase 2 solved the two end-to-end blockers the Phase-1 probe surfaced by
        # FORCING the OAuth flow at connect (osia.mcp_client.oauth.force_oauth_login,
        # called from manager._serve gated on static_client):
        #   1) Google's servers return HTTP 200 (unauthenticated) on initialize AND
        #      tools/list — they only 401 on a real tool CALL — so the SDK's
        #      401-driven OAuthClientProvider never fired at connect (false CONNECTED,
        #      no token). force_oauth_login drives the authorization-code grant
        #      DIRECTLY on the connect path (OAUTH_CONNECT_TIMEOUT=420 s), so login
        #      completes BEFORE status goes CONNECTED — never via the 25 s tool-call
        #      wrapper that would cancel it.
        #   2) Scope: the SDK overwrites client_metadata.scope with ALL PRM scopes at
        #      its Step 3 — but only INSIDE the 401 branch. Driving the flow directly
        #      bypasses that, so the least-privilege ``oauth_scopes`` below is what
        #      lands in the authorize URL.
        # The well-known Google endpoints are seeded into oauth_metadata at connect
        # (the server 200s, so the SDK never discovers them); they ride the headless
        # reconnect path via mcp_servers (see _mcp_upsert_server / _mcp_build_connect_cfg).
        # ``oauth_token_endpoint_auth_method:"client_secret_post"`` (WOR-100 Phase 2):
        # the real Google login confirmed the "Desktop app" client REQUIRES its
        # client_secret at the token endpoint — a public-PKCE ("none") exchange 400s
        # "client_secret is missing". The user pastes BOTH the client_id AND the
        # client_secret (both stored in the gitignored oauth_tokens.json, NEVER in
        # mcp_servers); the secret rides the token POST via the SDK's
        # prepare_token_auth (client_secret in the request body for client_secret_post).
        {"id": "google-drive", "name": "Google Drive", "desc_key": "mcp.desc.gdrive",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://drivemcp.googleapis.com/mcp/v1", "auth_type": "oauth",
         "token_env": None, "needs_dir": False, "oauth_no_dcr": True,
         # WOR-100: same Google MCP gateway bug (#229) — connectable but badged.
         "temporarily_unavailable": True,
         "oauth_scopes": "https://www.googleapis.com/auth/drive.readonly https://www.googleapis.com/auth/drive.file",
         "oauth_token_endpoint_auth_method": "client_secret_post",
         "oauth_issuer": "https://accounts.google.com",
         "oauth_authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
         "oauth_token_endpoint": "https://oauth2.googleapis.com/token"},
        # WOR-101 Phase 2: the normal visible Gmail option is native OSIA Gmail
        # REST, not the broken Google Gmail MCP gateway. The legacy MCP code can
        # stay as a future fallback, but this card no longer points users at the
        # legacy Google Gmail MCP endpoint.
        {"id": "gmail", "name": "Gmail", "desc_key": "mcp.desc.gmail",
         "transport": "native", "command": None, "args": [], "url": "",
         "auth_type": "native_oauth", "token_env": None, "needs_dir": False,
         "native_integration": "gmail-rest"},
        {"id": "gmail-mcp-legacy", "name": "Gmail (legacy MCP)",
         "desc_key": "mcp.desc.gmail_legacy",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://gmailmcp.googleapis.com/mcp/v1", "auth_type": "oauth",
         "token_env": None, "needs_dir": False, "oauth_no_dcr": True,
         "temporarily_unavailable": True, "hidden": True,
         "oauth_scopes": "https://mail.google.com/",
         "oauth_token_endpoint_auth_method": "client_secret_post",
         "oauth_issuer": "https://accounts.google.com",
         "oauth_authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
         "oauth_token_endpoint": "https://oauth2.googleapis.com/token"},
        # ── WOR-94: vendor-maintained remote MCP connectors ──────────────────
        # Same OAuth-DCR shape as Notion/Linear above; they inherit the working
        # Dynamic-Client-Registration + mobile-OAuth path with NO new machinery.
        # Transport is streamable_http for all (the manager does not support
        # ``sse`` — see SUPPORTED_TRANSPORTS in osia.mcp_client.manager). URLs
        # verified against official vendor docs + live OAuth metadata (RFC 7591
        # DCR confirmed) as of 2026-06; an entry is connectable iff its ``url``
        # is non-empty (see _mcp_connectable).
        {"id": "sentry", "name": "Sentry", "desc_key": "mcp.desc.sentry",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.sentry.dev/mcp", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        {"id": "stripe", "name": "Stripe", "desc_key": "mcp.desc.stripe",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.stripe.com", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        {"id": "vercel", "name": "Vercel", "desc_key": "mcp.desc.vercel",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.vercel.com", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        {"id": "supabase", "name": "Supabase", "desc_key": "mcp.desc.supabase",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.supabase.com/mcp", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        {"id": "neon", "name": "Neon", "desc_key": "mcp.desc.neon",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.neon.tech/mcp", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        {"id": "atlassian", "name": "Atlassian", "desc_key": "mcp.desc.atlassian",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.atlassian.com/v1/mcp", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        {"id": "canva", "name": "Canva", "desc_key": "mcp.desc.canva",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.canva.com/mcp", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        {"id": "paypal", "name": "PayPal", "desc_key": "mcp.desc.paypal",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "https://mcp.paypal.com/mcp", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        # ── WOR-94: present but DISABLED (``url`` left empty → _mcp_connectable
        # returns False, exactly like legacy Google Drive above). Each HAS a
        # verified official remote MCP endpoint, but it does NOT support open
        # RFC 7591 Dynamic Client Registration, which OSIA's OAuth substrate
        # REQUIRES (the SDK auto-registers — there is no pre-registered
        # client_id path; see osia.mcp_client.oauth). Fill ``url`` to enable
        # once the connector offers zero-config DCR.
        # TODO(WOR-94): Asana V2 streamable_http endpoint is
        #   https://mcp.asana.com/v2/mcp, but "Dynamic client registration is not
        #   supported with Asana's V2 MCP Server" (clients must pre-register a
        #   client_id). The old /sse beta endpoint was shut down 2026-05-11.
        {"id": "asana", "name": "Asana", "desc_key": "mcp.desc.asana",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        # TODO(WOR-94): HubSpot endpoint is https://mcp.hubspot.com (bare host,
        #   streamable_http) but exposes NO registration_endpoint — the user must
        #   manually create an "MCP Auth App" for a client_id/secret (no DCR).
        {"id": "hubspot", "name": "HubSpot", "desc_key": "mcp.desc.hubspot",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
        # TODO(WOR-94): Figma endpoint is https://mcp.figma.com/mcp (beta,
        #   streamable_http) but its DCR registration endpoint returns 403 for
        #   non-allowlisted clients (the mcp:connect scope is gated to Figma's
        #   pre-approved MCP catalog). Enable once OSIA is allowlisted by Figma.
        {"id": "figma", "name": "Figma", "desc_key": "mcp.desc.figma",
         "transport": "streamable_http", "command": None, "args": [],
         "url": "", "auth_type": "oauth",
         "token_env": None, "needs_dir": False},
    ]

    # WOR-92: connector IDENTITY (id/name/desc_key) has ONE source of truth in
    # the Qt-free osia.mcp_client.catalog — the module the agent's connector-
    # awareness prompt reads SERVER-SIDE, so PC and mobile agree. _MCP_CATALOG
    # above mirrors those values and adds the GUI-only transport/url/auth/oauth_*
    # connection fields. Assert at import that the two cannot DRIFT: a mismatch
    # fails fast in development (the GUI won't start) so it can never ship.
    # Import-guarded so a missing module degrades gracefully; a real drift raises
    # loudly. Plain loops (NOT comprehensions) on purpose — a class-body
    # comprehension cannot see class-body locals (Python class-scope rule).
    try:
        from osia.mcp_client.catalog import catalog_by_id as _wor92_by_id
        _wor92_meta = _wor92_by_id()
        _wor92_gui_ids = set()
        _wor92_drift = []
        for _wor92_e in _MCP_CATALOG:
            _wor92_gui_ids.add(_wor92_e["id"])
            _wor92_m = _wor92_meta.get(_wor92_e["id"])
            if (_wor92_m is None
                    or _wor92_m.get("name") != _wor92_e["name"]
                    or _wor92_m.get("desc_key") != _wor92_e["desc_key"]):
                _wor92_drift.append(_wor92_e["id"])
        _wor92_missing = []
        for _wor92_mid in _wor92_meta:
            if _wor92_mid not in _wor92_gui_ids:
                _wor92_missing.append(_wor92_mid)
        if _wor92_drift or _wor92_missing:
            raise RuntimeError(
                "WOR-92: _MCP_CATALOG drifted from osia.mcp_client.catalog "
                f"(identity mismatch={_wor92_drift}, missing_in_gui="
                f"{_wor92_missing}); keep id/name/desc_key in sync — catalog.py "
                "is the single source."
            )
        # Success path: drop the scratch names so they aren't left as class
        # attributes (a drift instead propagates the RuntimeError, by design).
        del (_wor92_by_id, _wor92_meta, _wor92_gui_ids, _wor92_drift,
             _wor92_e, _wor92_m, _wor92_missing, _wor92_mid)
    except ImportError:
        pass

    # (background, foreground) per status — inline-styled so no global QSS edit.
    def _build_mcp_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._mcp_title = QLabel(i18n.t("settings.mcp"))
        self._mcp_title.setObjectName("sectionTitle")
        self._mcp_title.setWordWrap(True)
        self._mcp_sub = QLabel(i18n.t("settings.mcp_sub"))
        self._mcp_sub.setObjectName("sectionSub")
        self._mcp_sub.setWordWrap(True)
        self._mcp_desc = QLabel(i18n.t("settings.mcp_desc"))
        self._mcp_desc.setObjectName("sectionDesc")
        self._mcp_desc.setWordWrap(True)
        header = QHBoxLayout()
        header.addWidget(self._mcp_title, 1)
        self._mcp_add_btn = QPushButton("+")
        self._mcp_add_btn.setObjectName("mcpAddButton")
        self._mcp_add_btn.setFixedSize(28, 28)
        self._mcp_add_btn.setAccessibleName(i18n.t("mcp.add_custom"))
        self._mcp_add_btn.setToolTip(i18n.t("mcp.add_custom"))
        self._mcp_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mcp_add_btn.clicked.connect(self._on_mcp_add_custom)
        header.addWidget(self._mcp_add_btn)
        l.addLayout(header)
        l.addWidget(self._mcp_sub)
        l.addWidget(self._mcp_desc)

        # WOR-44 P3 (refine) — connector DROPDOWN instead of a long stacked card
        # list (mirrors the AI/voice provider selectors): a label + combo row,
        # then ONE panel below for the selected connector only. Keeping a single
        # panel live at a time keeps the page compact (no width/height blowout
        # past POPUP_W / the 640 max) and means the status poll only ever
        # repaints the one visible pill.
        sel_row = QHBoxLayout()
        self._mcp_select_label = QLabel(i18n.t("mcp.select_label"))
        self._mcp_select_label.setObjectName("fieldLabel")
        self._mcp_select_label.setMinimumWidth(96)
        self._mcp_select_label.setWordWrap(True)
        self._mcp_combo = QComboBox()
        self._mcp_combo.setObjectName("voiceCombo")
        _cap_combo_width(self._mcp_combo)   # never let a long name inflate width
        self._mcp_combo.currentIndexChanged.connect(self._on_mcp_select)
        sel_row.addWidget(self._mcp_select_label)
        sel_row.addWidget(self._mcp_combo, 1)
        l.addLayout(sel_row)

        # Single selected-connector panel host (rebuilt in place on selection
        # change / add / remove / language switch — never a stacked list).
        panel_wrap = QWidget()
        self._mcp_panel_host = QVBoxLayout(panel_wrap)
        self._mcp_panel_host.setContentsMargins(0, 0, 0, 0)
        self._mcp_panel_host.setSpacing(8)
        l.addWidget(panel_wrap)

        # Per-id widget refs — only the SELECTED connector's widgets are live at
        # a time (the panel holds one connector); handlers index by id.
        self._mcp_pills: dict = {}
        self._mcp_buttons: dict = {}
        self._mcp_token_inputs: dict = {}
        self._mcp_client_id_inputs: dict = {}   # WOR-100: non-DCR OAuth client_id
        self._mcp_client_secret_inputs: dict = {}   # WOR-100 Ph2: non-DCR client_secret
        self._mcp_dir_inputs: dict = {}
        self._mcp_extra_inputs: dict = {}   # {id: {env_var: QLineEdit}}
        self._gmail_rest_account_labels: dict = {}
        self._gmail_rest_capability_badges: dict = {}
        self._gmail_rest_capability_labels: dict = {}
        self._gmail_rest_upgrade_buttons: dict = {}
        self._gmail_rest_upgrade_info_badges: dict = {}
        # Optimistic transient state per id: {id: (visual_state, resolve_set, ticks)}
        self._mcp_pending: dict = {}
        # Catalog + custom entries by id (rebuilt by _render_mcp) and the
        # currently-selected connector id (UI-only state; survives rebuilds).
        self._mcp_entries: dict = {}
        self._mcp_selected_id = None

        return wrap

    def _mcp_connectable(self, entry: dict) -> bool:
        """A server is connectable now iff the manager supports its transport
        AND, for OAuth servers (WOR-44 Phase 5, 5-oauth-a), it has a non-empty
        URL (the OAuth flow needs an endpoint). Kept in lockstep with the
        server's _mcp_connectable (osia/server/server.py) so PC and mobile agree
        on what the manager can connect. (Any URL-less OAuth catalog entry —
        e.g. the WOR-94 vendors shipped DISABLED with url="" — therefore stays
        non-connectable, showing the disabled OAuth label, until its URL is
        wired. Google Drive was enabled in WOR-100 Phase 2; visible Gmail is now
        native REST and handled by its own branch.)"""
        try:
            from osia.mcp_client import SUPPORTED_TRANSPORTS
        except Exception:
            SUPPORTED_TRANSPORTS = ("stdio",)
        if self._is_gmail_rest_entry(entry):
            return True
        return (
            entry.get("transport") in SUPPORTED_TRANSPORTS
            and (
                entry.get("auth_type") != "oauth"
                or bool(str(entry.get("url") or "").strip())
            )
        )

    @staticmethod
    def _is_gmail_rest_entry(entry: dict | None) -> bool:
        return bool(
            isinstance(entry, dict)
            and entry.get("id") == "gmail"
            and entry.get("native_integration") == "gmail-rest"
        )

    def _make_google_oauth_guide_button(
        self, entry: dict, *, mode: str | None = None
    ) -> QPushButton:
        guide_btn = QPushButton(i18n.t("mcp.setup_guide"))
        guide_btn.setObjectName("ghostBtn")
        guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        def _open_oauth_wizard(_=False, e=entry, wizard_mode=mode):
            try:
                from osia.gui.mcp_oauth_wizard import _MCPOAuthWizardDialog
                _MCPOAuthWizardDialog(self, e, mode=wizard_mode).exec()
            except Exception:
                pass

        guide_btn.clicked.connect(_open_oauth_wizard)
        return guide_btn

    def _gmail_rest_client(self) -> dict:
        """Return stored native Gmail client fields, falling back to legacy setup."""
        for key in ("gmail-rest", "gmail"):
            try:
                client = get_oauth_client(key)
            except Exception:
                client = {}
            if isinstance(client, dict) and client.get("client_id"):
                return dict(client)
        return {}

    def _save_gmail_rest_client_from_fields(self) -> None:
        cidin = self._mcp_client_id_inputs.get("gmail")
        csecin = self._mcp_client_secret_inputs.get("gmail")
        client_id = cidin.text().strip() if cidin else ""
        client_secret = csecin.text().strip() if csecin else ""
        if not client_id and not client_secret:
            return
        if not client_id:
            self._mcp_flag_required(cidin)
            raise ValueError("missing Gmail OAuth client id")
        existing = self._gmail_rest_client()
        if (
            not client_secret
            and isinstance(existing, dict)
            and str(existing.get("client_id") or "").strip() == client_id
            and str(existing.get("client_secret") or "").strip()
        ):
            client_secret = str(existing.get("client_secret") or "").strip()
        redirect_uris = ["http://127.0.0.1:8975/callback"]
        try:
            from osia.integrations.google_oauth import mobile_redirect_uri

            mobile_callback = mobile_redirect_uri()
            if mobile_callback:
                redirect_uris.append(mobile_callback)
        except Exception:
            pass
        client = {
            "client_id": client_id,
            "redirect_uris": redirect_uris,
            "token_endpoint_auth_method": (
                "client_secret_post" if client_secret else "none"
            ),
        }
        if client_secret:
            client["client_secret"] = client_secret
        set_oauth_client("gmail-rest", client)

    def _mcp_saved_servers(self) -> list:
        out = []
        for s in (get_setting("mcp_servers", []) or []):
            if isinstance(s, dict) and s.get("id"):
                out.append(s)
        return out

    def _mcp_upsert_server(self, cfg: dict) -> None:
        """Persist a NON-secret server config into the mcp_servers setting
        (replace by id, else append). Never stores tokens (env is {})."""
        clean = {
            "id": cfg["id"], "name": cfg.get("name", cfg["id"]),
            "transport": cfg.get("transport", "stdio"),
            "command": cfg.get("command"), "args": list(cfg.get("args") or []),
            "url": cfg.get("url"), "env": {},
            "auth_type": cfg.get("auth_type", "none"),
            "enabled": bool(cfg.get("enabled", False)),
            "token_env": cfg.get("token_env"),
            # Non-secret extra env values for custom stdio servers round-trip here so
            # the field re-prefills on reopen; tokens NEVER live here.
            "extra_env": dict(cfg.get("extra_env") or {}),
            "custom": bool(cfg.get("custom", False)),
        }
        # WOR-100: carry the NON-secret non-DCR markers so the headless reconnect
        # path (reconcile/boot → build_headless_connect_cfg → dict(saved)) takes the
        # pre-registered-client path after a restart. Added ONLY for non-DCR
        # connectors, so ordinary DCR entries keep their exact persisted shape. The
        # client_id/secret are NOT here — they live in the gitignored oauth_tokens.json.
        if cfg.get("oauth_no_dcr"):
            clean["oauth_no_dcr"] = True
            clean["oauth_scopes"] = cfg.get("oauth_scopes") or None
            clean["oauth_token_endpoint_auth_method"] = (
                cfg.get("oauth_token_endpoint_auth_method") or None
            )
            # WOR-100 Phase 2: the well-known AS endpoints (non-secret) so the
            # headless reconnect path (build_headless_connect_cfg = dict(saved))
            # can seed oauth_metadata and force the flow after a restart.
            clean["oauth_issuer"] = cfg.get("oauth_issuer") or None
            clean["oauth_authorization_endpoint"] = (
                cfg.get("oauth_authorization_endpoint") or None
            )
            clean["oauth_token_endpoint"] = cfg.get("oauth_token_endpoint") or None
        with settings_transaction():
            servers = [s for s in self._mcp_saved_servers() if s.get("id") != cfg["id"]]
            servers.append(clean)
            set_setting("mcp_servers", servers)

    def _mcp_set_enabled(self, server_id: str, enabled: bool) -> None:
        with settings_transaction():
            servers = self._mcp_saved_servers()
            changed = False
            for s in servers:
                if s.get("id") == server_id:
                    s["enabled"] = enabled
                    changed = True
            if changed:
                set_setting("mcp_servers", servers)

    def _mcp_remove_saved(self, server_id: str) -> None:
        with settings_transaction():
            servers = [s for s in self._mcp_saved_servers() if s.get("id") != server_id]
            set_setting("mcp_servers", servers)

    def _mcp_all_entries(self) -> list:
        """Ordered connector entries for the dropdown: every catalog server,
        then any user-added custom (non-catalog) saved servers. (Filesystem and
        Brave Search are intentionally absent from the catalog — each duplicates
        a native OSIA capability; see _MCP_CATALOG.)"""
        catalog_ids = {e["id"] for e in self._MCP_CATALOG}
        out = [e for e in self._MCP_CATALOG if not e.get("hidden")]
        for s in self._mcp_saved_servers():
            sid = s["id"]
            if sid in catalog_ids:
                continue
            out.append({
                "id": sid, "name": s.get("name", sid),
                "transport": s.get("transport", "stdio"),
                "command": s.get("command"), "args": list(s.get("args") or []),
                "url": s.get("url"), "auth_type": s.get("auth_type", "none"),
                "token_env": s.get("token_env"), "needs_dir": False,
                "custom": True, "desc_key": None,
            })
        return out

    def _render_mcp(self) -> None:
        """Repopulate the connector dropdown (catalog + custom) and render the
        selected connector's panel. Safe to call repeatedly (load, add, remove,
        language change). The poll then tracks every connector's status via the
        manager snapshot, but only the visible pill is painted."""
        entries = self._mcp_all_entries()
        self._mcp_entries = {e["id"]: e for e in entries}
        self._mcp_custom_ids = {e["id"] for e in entries if e.get("custom")}
        combo = self._mcp_combo
        combo.blockSignals(True)
        combo.clear()
        for e in entries:
            combo.addItem(e.get("name", e["id"]), e["id"])
        # Keep the prior selection if it still exists, else default to the first.
        sel = self._mcp_selected_id
        if sel not in self._mcp_entries:
            sel = entries[0]["id"] if entries else None
        self._mcp_selected_id = sel
        if sel is not None:
            for i in range(combo.count()):
                if combo.itemData(i) == sel:
                    combo.setCurrentIndex(i)
                    break
        combo.blockSignals(False)
        self._render_mcp_panel(sel)

    def _render_mcp_panel(self, sid) -> None:
        """Rebuild the single selected-connector panel in place, resetting the
        per-id widget refs to just this connector (only one panel is ever live).
        Reuses _build_mcp_card so every field / token / extra-env / Connect path
        is byte-identical to before — only how many cards exist changed."""
        host = self._mcp_panel_host
        while host.count():
            item = host.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._mcp_pills = {}
        self._mcp_buttons = {}
        self._mcp_cancel_buttons = {}   # WOR-97: OAuth "Cancel" btns (per id)
        self._mcp_switch_buttons = {}   # WOR-98: OAuth "Switch account" btns (per id)
        self._mcp_token_inputs = {}
        self._mcp_client_id_inputs = {}   # WOR-100: non-DCR OAuth client_id field
        self._mcp_client_secret_inputs = {}   # WOR-100 Ph2: non-DCR client_secret field
        self._mcp_dir_inputs = {}
        self._mcp_extra_inputs = {}
        self._gmail_rest_account_labels = {}
        self._gmail_rest_capability_badges = {}
        self._gmail_rest_capability_labels = {}
        self._gmail_rest_upgrade_buttons = {}
        self._gmail_rest_upgrade_info_badges = {}
        entry = self._mcp_entries.get(sid)
        if entry is None:
            return
        saved = next(
            (s for s in self._mcp_saved_servers() if s.get("id") == sid), None
        )
        host.addWidget(
            self._build_mcp_card(entry, saved, bool(entry.get("custom")))
        )
        self._refresh_mcp_status()

    def _on_mcp_select(self, _idx: int) -> None:
        sid = self._mcp_combo.currentData()
        self._mcp_selected_id = sid
        self._render_mcp_panel(sid)

    def _build_mcp_card(self, entry: dict, saved: dict, is_custom: bool) -> QWidget:
        sid = entry["id"]
        row = QFrame()
        row.setObjectName("providerCard")
        v = QVBoxLayout(row)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(6)

        # Header — name + status pill.
        head = QHBoxLayout()
        head.setSpacing(6)
        name = QLabel(entry.get("name", sid))
        name.setObjectName("providerName")
        head.addWidget(name)
        # WOR-100: a connector flagged ``temporarily_unavailable`` (Gmail/Drive —
        # the Google MCP gateway has a server-side scope bug, #229) shows a subtle
        # badge + a hover tooltip making clear it's Google's issue, not OSIA's.
        # Added INLINE in the existing header (before the stretch) — no new row,
        # so card layout/sizing is unchanged; gated, so other connectors are
        # byte-for-byte identical.
        if entry.get("temporarily_unavailable"):
            badge = QLabel(i18n.t("mcp.badge_unavailable"))
            badge.setObjectName("providerSub")
            badge.setStyleSheet(
                f"color: {self._theme.palette.warning}; font-size: 11px;"
            )
            badge.setToolTip(i18n.t("mcp.tooltip_google_bug"))
            head.addWidget(badge)
        if self._is_gmail_rest_entry(entry):
            badge = QLabel(i18n.t("mcp.badge_readonly"))
            badge.setObjectName("providerSub")
            badge.setStyleSheet("font-size: 11px;")
            self._gmail_rest_capability_badges[sid] = badge
            head.addWidget(badge)
        head.addStretch(1)
        pill = QLabel("")
        pill.setObjectName("mcpPill")
        self._set_mcp_pill(pill, "disconnected")
        self._mcp_pills[sid] = pill
        head.addWidget(pill)
        v.addLayout(head)

        # Descriptor.
        if is_custom:
            target = entry.get("command") or entry.get("url") or ""
            desc_txt = f"{entry.get('transport', 'stdio')} · {target}"
        else:
            desc_txt = i18n.t(entry["desc_key"]) if entry.get("desc_key") else ""
        if desc_txt:
            desc = QLabel(desc_txt)
            desc.setObjectName("providerSub")
            desc.setWordWrap(True)
            v.addWidget(desc)

        if self._is_gmail_rest_entry(entry):
            account = QLabel("")
            account.setObjectName("providerSub")
            account.setWordWrap(True)
            self._gmail_rest_account_labels[sid] = account
            v.addWidget(account)
            self._update_gmail_rest_account_label()

            capability = QLabel("")
            capability.setObjectName("providerSub")
            capability.setWordWrap(True)
            self._gmail_rest_capability_labels[sid] = capability
            v.addWidget(capability)
            self._update_gmail_rest_capability_label()

            client = self._gmail_rest_client()
            client_configured = bool(client.get("client_id"))
            show_credential_fields = (
                not client_configured or self._gmail_rest_credentials_editing
            )
            if show_credential_fields:
                cidlab = QLabel(i18n.t("mcp.lbl_client_id"))
                cidlab.setObjectName("providerSub")
                cidlab.setWordWrap(True)
                v.addWidget(cidlab)
                cidin = QLineEdit(str(client.get("client_id") or ""))
                cidin.setObjectName("keyInput")
                cidin.setPlaceholderText(i18n.t("mcp.gmail_ph_client_id"))
                self._mcp_client_id_inputs[sid] = cidin
                v.addWidget(cidin)

                cseclab = QLabel(i18n.t("mcp.lbl_client_secret"))
                cseclab.setObjectName("providerSub")
                cseclab.setWordWrap(True)
                v.addWidget(cseclab)
                csecin = QLineEdit("")
                csecin.setObjectName("keyInput")
                csecin.setEchoMode(QLineEdit.EchoMode.Password)
                csecin.setPlaceholderText(
                    i18n.t("mcp.ph_client_secret_replace")
                    if client_configured
                    else i18n.t("mcp.gmail_ph_client_secret")
                )
                self._mcp_client_secret_inputs[sid] = csecin
                v.addWidget(csecin)
            else:
                configured = QLabel(i18n.t("mcp.gmail_credentials_configured"))
                configured.setObjectName("providerSub")
                configured.setWordWrap(True)
                v.addWidget(configured)

                cred_actions = QHBoxLayout()
                cred_actions.setSpacing(6)
                edit_btn = QPushButton(i18n.t("mcp.gmail_edit_credentials"))
                edit_btn.setObjectName("ghostBtn")
                edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)

                def _edit_gmail_credentials(_=False):
                    self._gmail_rest_credentials_editing = True
                    self._render_mcp_panel("gmail")

                edit_btn.clicked.connect(_edit_gmail_credentials)
                cred_actions.addWidget(edit_btn)
                cred_actions.addStretch(1)
                v.addLayout(cred_actions)

            v.addWidget(self._make_google_oauth_guide_button(entry, mode="gmail-rest"))

        connectable = self._mcp_connectable(entry)

        # Filesystem needs an allowed directory. Default to ~/Documents when it
        # exists (NEVER the whole home dir — that would expose ~/.osia, which
        # holds api_keys.json); otherwise leave empty to force a deliberate
        # choice. The model can read/write everything under the chosen folder.
        if entry.get("needs_dir"):
            saved_args = (saved or {}).get("args") or []
            base = len(entry.get("args") or [])
            if len(saved_args) > base:
                cur_dir = saved_args[base]
            else:
                docs = Path.home() / "Documents"
                cur_dir = str(docs) if docs.is_dir() else ""
            dlab = QLabel(i18n.t("mcp.lbl_dir"))
            dlab.setObjectName("providerSub")
            v.addWidget(dlab)
            din = QLineEdit(cur_dir)
            din.setObjectName("keyInput")
            din.setPlaceholderText(i18n.t("mcp.ph_dir"))
            self._mcp_dir_inputs[sid] = din
            v.addWidget(din)

        # Token + extra-env fields only for CONNECTABLE token servers — a field
        # the user can't act on (a disabled OAuth/HTTP card) would be misleading
        # and its value would never be saved.
        if connectable and entry.get("auth_type") == "token":
            tlab = QLabel(i18n.t("mcp.lbl_token"))
            tlab.setObjectName("providerSub")
            v.addWidget(tlab)
            tin = QLineEdit(get_mcp_token(sid))
            tin.setObjectName("keyInput")
            tin.setEchoMode(QLineEdit.EchoMode.Password)
            tin.setPlaceholderText(i18n.t("mcp.ph_token"))
            self._mcp_token_inputs[sid] = tin
            v.addWidget(tin)

        # A PRE-REGISTERED (non-DCR) OAuth connector needs the user's own OAuth
        # client_id. Rendered like the token field, but the value is stored in the
        # gitignored oauth_tokens.json (under the per-server ``static_client``
        # blob) — NEVER in mcp_servers. Only for connectable oauth_no_dcr cards
        # (a field on a disabled card would be misleading and never saved).
        if connectable and entry.get("auth_type") == "oauth" and entry.get("oauth_no_dcr"):
            cidlab = QLabel(i18n.t(
                entry.get("oauth_client_id_label_key") or "mcp.lbl_client_id"
            ))
            cidlab.setObjectName("providerSub")
            cidlab.setWordWrap(True)
            v.addWidget(cidlab)
            try:
                cur_cid = str(
                    ((get_mcp_oauth(sid) or {}).get("static_client") or {}).get("client_id") or ""
                )
            except Exception:
                cur_cid = ""
            cidin = QLineEdit(cur_cid)
            cidin.setObjectName("keyInput")
            cidin.setPlaceholderText(i18n.t(
                entry.get("oauth_client_id_ph_key") or "mcp.ph_client_id"
            ))
            self._mcp_client_id_inputs[sid] = cidin
            v.addWidget(cidin)
            # Some pre-registered clients require a client_secret at the token
            # endpoint (oauth_token_endpoint_auth_method=client_secret_post), so
            # a MASKED secret field sits next to the client_id. Like the
            # client_id, the value lives in the gitignored oauth_tokens.json (the
            # per-server ``static_client`` blob) — NEVER in mcp_servers.
            cseclab = QLabel(i18n.t(
                entry.get("oauth_client_secret_label_key")
                or "mcp.lbl_client_secret"
            ))
            cseclab.setObjectName("providerSub")
            cseclab.setWordWrap(True)
            v.addWidget(cseclab)
            try:
                cur_csec = str(
                    ((get_mcp_oauth(sid) or {}).get("static_client") or {}).get("client_secret") or ""
                )
            except Exception:
                cur_csec = ""
            csecin = QLineEdit(cur_csec)
            csecin.setObjectName("keyInput")
            csecin.setEchoMode(QLineEdit.EchoMode.Password)
            csecin.setPlaceholderText(i18n.t(
                entry.get("oauth_client_secret_ph_key")
                or "mcp.ph_client_secret"
            ))
            self._mcp_client_secret_inputs[sid] = csecin
            v.addWidget(csecin)
            # WOR-100 Phase 2: the Google setup guide is provider-specific, so it
            # stays only on Gmail/Drive. Slack has its own app setup flow.
            if sid in ("google-drive", "gmail"):
                v.addWidget(self._make_google_oauth_guide_button(entry))

        if connectable:
            saved_extra = (saved or {}).get("extra_env") or {}
            for spec in entry.get("extra_env") or []:
                var = spec.get("var")
                if not var:
                    continue
                elab = QLabel(i18n.t(spec.get("label_key", "")))
                elab.setObjectName("providerSub")
                v.addWidget(elab)
                ein = QLineEdit(str(saved_extra.get(var, "")))
                ein.setObjectName("keyInput")
                if spec.get("ph_key"):
                    ein.setPlaceholderText(i18n.t(spec["ph_key"]))
                self._mcp_extra_inputs.setdefault(sid, {})[var] = ein
                v.addWidget(ein)

        # Action row.
        actions = QHBoxLayout()
        actions.setSpacing(6)
        actions.addStretch(1)
        if connectable:
            if self._is_gmail_rest_entry(entry):
                upgrade_btn = QPushButton(i18n.t("mcp.gmail_upgrade"))
                upgrade_btn.setObjectName("ghostBtn")
                upgrade_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                upgrade_btn.clicked.connect(self._on_gmail_rest_upgrade_permissions)
                upgrade_btn.setVisible(False)
                self._gmail_rest_upgrade_buttons[sid] = upgrade_btn
                actions.addWidget(upgrade_btn)
                upgrade_info = _InfoBadge("mcp.gmail_upgrade_hint")
                upgrade_info.setVisible(False)
                self._gmail_rest_upgrade_info_badges[sid] = upgrade_info
                actions.addWidget(upgrade_info)
                btn = QPushButton(i18n.t("mcp.gmail_connect"))
                btn.setObjectName("primaryBtn")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(
                    lambda _=False, e=entry: self._on_gmail_rest_toggle(e)
                )
                self._mcp_buttons[sid] = btn
                actions.addWidget(btn)
                v.addLayout(actions)
                self._refresh_gmail_rest_status()
                return row
            # WOR-44 Phase 5 (5-oauth-a): OAuth connectors get a distinct
            # "Connect with OAuth" label (the click still routes through the
            # same _on_mcp_toggle → _on_mcp_connect path; the manager opens the
            # browser and the loopback callback completes the login).
            connect_label = (
                i18n.t("mcp.connect_oauth")
                if entry.get("auth_type") == "oauth"
                else i18n.t("mcp.connect")
            )
            btn = QPushButton(connect_label)
            btn.setObjectName("primaryBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, e=entry: self._on_mcp_toggle(e))
            self._mcp_buttons[sid] = btn
            actions.addWidget(btn)
            # WOR-97: a "Cancel" control for OAuth connectors only, shown ONLY
            # while the pill is "connecting" (an interactive login can be
            # abandoned — create-account/closed-browser/Error 1033). Built hidden;
            # _refresh_mcp_status toggles its visibility per tick on the pill state.
            if entry.get("auth_type") == "oauth":
                cancel_btn = QPushButton(i18n.t("mcp.cancel"))
                cancel_btn.setObjectName("ghostBtn")
                cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                cancel_btn.clicked.connect(
                    lambda _=False, e=entry: self._on_mcp_cancel(e)
                )
                cancel_btn.setVisible(False)
                self._mcp_cancel_buttons[sid] = cancel_btn
                actions.addWidget(cancel_btn)
                # WOR-98: a "Switch account" control for OAuth connectors only,
                # shown ONLY while the pill is "connected" (revoke the grant +
                # forget the DCR client → next Connect re-runs DCR + a fresh
                # login / different account). Built hidden; _refresh_mcp_status
                # toggles its visibility per tick on the pill state (never shown
                # at the same time as Cancel, which is "connecting"-only).
                switch_btn = QPushButton(i18n.t("mcp.switch_account"))
                switch_btn.setObjectName("ghostBtn")
                switch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                switch_btn.clicked.connect(
                    lambda _=False, e=entry: self._on_mcp_switch_account(e)
                )
                switch_btn.setVisible(False)
                self._mcp_switch_buttons[sid] = switch_btn
                actions.addWidget(switch_btn)
        else:
            reason = "mcp.oauth_soon" if entry.get("auth_type") == "oauth" else "mcp.transport_soon"
            soon = QPushButton(i18n.t(reason))
            soon.setObjectName("ghostBtn")
            soon.setEnabled(False)
            actions.addWidget(soon)
        if is_custom:
            rm = QPushButton("✕")
            rm.setObjectName("convDel")
            rm.setFixedSize(28, 28)
            rm.setCursor(Qt.CursorShape.PointingHandCursor)
            rm.setToolTip(i18n.t("mcp.remove"))
            rm.clicked.connect(lambda _=False, i=sid: self._on_mcp_remove_custom(i))
            actions.addWidget(rm)
        v.addLayout(actions)
        return row

    def _set_mcp_pill(self, pill: QLabel, state: str) -> None:
        if state not in {"connected", "connecting", "failed", "disconnected"}:
            state = "disconnected"
        # Re-apply ONLY when the state actually changed. The status poll calls
        # this every ~1.2s; re-setting an identical stylesheet forces Qt to
        # re-parse it each tick — the source of the "Could not parse stylesheet"
        # console spam. The last-applied state is cached on the pill itself; a
        # freshly rebuilt pill has no cache, so a new panel always paints once,
        # and a language switch rebuilds the pill so its text re-translates.
        if getattr(pill, "_mcp_state", None) == state:
            return
        pill._mcp_state = state
        palette = self._theme.palette
        colors = {
            "connected": (palette.success, palette.background),
            "connecting": (palette.warning, palette.background),
            "failed": (palette.error, palette.background),
            "disconnected": (palette.border, palette.muted_text),
        }
        bg, fg = colors[state]
        pill.setText(i18n.t("mcp.status_" + state))
        # Single closing brace: the trailing fragment was previously a NON-f
        # literal ending in "}}", so Qt saw a stray extra "}" and rejected the
        # whole rule as invalid QSS. One "}" closes the f-string's "{{" block.
        pill.setStyleSheet(
            f"QLabel{{background:{bg};color:{fg};border-radius:4px;"
            "padding:2px 9px;font-size:11px;font-weight:600;}"
        )

    @staticmethod
    def _mcp_flag_required(widget) -> None:
        """Outline a required-but-empty input in red so a no-op Connect is not
        silent. Cleared on the next render."""
        if widget is not None:
            error = get_theme_manager().palette.error
            widget.setStyleSheet(f"QLineEdit{{border:1px solid {error};}}")

    def _mcp_build_connect_cfg(self, entry: dict):
        """Return ``(connect_cfg, persist_cfg, token, client_id, client_secret)``.
        ``connect_cfg`` carries the token + any extra env in ``env`` (in-memory only,
        passed to the manager); ``persist_cfg`` never carries secrets (``env`` is
        always {} — non-secret extra-env values round-trip under ``extra_env``).
        ``client_id`` / ``client_secret`` (WOR-100) are the user's pre-registered
        OAuth credentials for a non-DCR connector (Google) — stored by the caller in
        the gitignored oauth_tokens.json, NEVER in persist_cfg/mcp_servers; "" for
        every other connector (and ``client_secret`` stays "" for a public-PKCE
        ``none`` client). Returns ``(None, None, "", "", "")`` on a validation
        failure (an empty required field is flagged red)."""
        sid = entry["id"]
        args = list(entry.get("args") or [])
        if entry.get("needs_dir"):
            din = self._mcp_dir_inputs.get(sid)
            d = din.text().strip() if din else ""
            if not d:
                # Never silently fall back to the whole home dir — require a
                # deliberate choice.
                self._mcp_flag_required(din)
                return None, None, "", "", ""
            args = args + [d]

        # Extra (non-secret) env fields for custom stdio servers.
        extra_env: dict = {}
        for spec in entry.get("extra_env") or []:
            var = spec.get("var")
            ein = self._mcp_extra_inputs.get(sid, {}).get(var)
            val = ein.text().strip() if ein else ""
            if not val and spec.get("required"):
                self._mcp_flag_required(ein)
                return None, None, "", "", ""
            if val:
                extra_env[var] = val

        persist = {
            "id": sid, "name": entry.get("name", sid),
            "transport": entry.get("transport", "stdio"),
            "command": entry.get("command"), "args": args,
            "url": entry.get("url"), "env": {},
            "auth_type": entry.get("auth_type", "none"), "enabled": True,
            "token_env": entry.get("token_env"),
            "extra_env": extra_env,
            "custom": bool(entry.get("custom", False)),
        }

        # WOR-100: carry the NON-secret non-DCR markers into persist_cfg so the
        # headless reconnect path (reconcile/boot, which reads mcp_servers via
        # build_headless_connect_cfg → dict(saved)) also takes the pre-registered
        # client path after a restart. These are non-secret (a bool, public scope
        # strings, an auth-method literal); the client_id/secret NEVER go here.
        if entry.get("oauth_no_dcr"):
            persist["oauth_no_dcr"] = True
            persist["oauth_scopes"] = entry.get("oauth_scopes") or None
            persist["oauth_token_endpoint_auth_method"] = (
                entry.get("oauth_token_endpoint_auth_method") or None
            )
            # WOR-100 Phase 2: the well-known AS endpoints (non-secret) used by
            # force_oauth_login to seed oauth_metadata at connect. In persist so
            # both connect_cfg (= dict(persist)) and the saved settings carry them.
            persist["oauth_issuer"] = entry.get("oauth_issuer") or None
            persist["oauth_authorization_endpoint"] = (
                entry.get("oauth_authorization_endpoint") or None
            )
            persist["oauth_token_endpoint"] = entry.get("oauth_token_endpoint") or None

        # WOR-100: a non-DCR OAuth connector requires the user's client_id. It is
        # AUTHORITATIVE from the field (empty → flag red + abort, like the dir /
        # extra-env required gates); the caller stores it in the gitignored
        # oauth_tokens.json, never in persist_cfg. WOR-100 Phase 2: a
        # ``client_secret_post`` connector (Google "Desktop app") ALSO needs its
        # client_secret at the token endpoint, so it is gated the SAME way (empty →
        # flag red + abort); a public-PKCE ``none`` client leaves it blank. The
        # secret comes from the masked field and is stored by the caller in the SAME
        # gitignored oauth_tokens.json — never in persist_cfg.
        client_id = ""
        client_secret = ""
        if entry.get("oauth_no_dcr"):
            cidin = self._mcp_client_id_inputs.get(sid)
            client_id = cidin.text().strip() if cidin else ""
            if not client_id:
                self._mcp_flag_required(cidin)
                return None, None, "", "", ""
            csecin = self._mcp_client_secret_inputs.get(sid)
            client_secret = csecin.text().strip() if csecin else ""
            if (
                str(entry.get("oauth_token_endpoint_auth_method") or "none")
                in ("client_secret_post", "client_secret_basic")
                and not client_secret
            ):
                self._mcp_flag_required(csecin)
                return None, None, "", "", ""

        # Build the in-memory connect env: the token (authoritative from the
        # field — empty means none) plus any extra-env values.
        env: dict = {}
        headers: dict = {}
        token = ""
        if entry.get("auth_type") == "token":
            tin = self._mcp_token_inputs.get(sid)
            token = tin.text().strip() if tin else ""
            if token and entry.get("token_env"):
                env[entry["token_env"]] = token
            # WOR-44 Phase 5: a streamable-HTTP server carries its token in an
            # in-memory Authorization header (no subprocess env). Built only for
            # the manager handshake — persist_cfg never gets a 'headers' key, so
            # the secret never reaches the git-tracked settings.json.
            if token and entry.get("transport") == "streamable_http":
                headers["Authorization"] = f"Bearer {token}"
        env.update(extra_env)
        connect = dict(persist)
        if env:
            connect["env"] = env
        if headers:
            connect["headers"] = headers
        return connect, persist, token, client_id, client_secret

    def _refresh_gmail_rest_status(self, *, force: bool = False) -> None:
        if self._gmail_rest_probe_busy:
            return
        if (
            not force
            and isinstance(self._gmail_rest_status, dict)
            and self._gmail_rest_status.get("status") == "connecting"
        ):
            return
        now = datetime.now()
        if (
            not force
            and now - self._gmail_rest_last_probe < timedelta(seconds=45)
        ):
            return
        self._gmail_rest_probe_busy = True
        self._gmail_rest_last_probe = now

        def _bg():
            try:
                from osia.tools.gmail import gmail_connection_status
                status = gmail_connection_status(validate=True)
            except Exception as exc:
                status = {
                    "status": "failed",
                    "connected": False,
                    "emailAddress": None,
                    "error": f"Gmail status check failed: {type(exc).__name__}",
                }
            self._gmail_rest_status_ready.emit(status)

        threading.Thread(
            target=_bg, name="osia-gmail-rest-status", daemon=True
        ).start()

    @Slot(dict)
    def _apply_gmail_rest_status(self, status: dict) -> None:
        self._gmail_rest_probe_busy = False
        if not isinstance(status, dict):
            status = {
                "status": "failed",
                "connected": False,
                "emailAddress": None,
                "error": "Gmail status check failed.",
            }
        clean_status = dict(status)
        oauth_done = bool(clean_status.pop("_oauthFlowDone", False))
        if oauth_done:
            self._gmail_rest_oauth_busy = False
        self._gmail_rest_status = clean_status
        self._update_gmail_rest_widgets()

    @staticmethod
    def _gmail_rest_status_after_oauth() -> dict:
        """Validate Gmail status after OAuth, with short propagation retries."""
        import time
        from osia.tools.gmail import gmail_connection_status

        last_status: dict = {}
        for delay_s in (0.0, 1.0, 2.0):
            if delay_s:
                time.sleep(delay_s)
            status = gmail_connection_status(validate=True)
            if isinstance(status, dict):
                last_status = status
                if status.get("connected"):
                    return status
        return last_status

    def _update_gmail_rest_widgets(self) -> None:
        status = self._gmail_rest_status if isinstance(
            self._gmail_rest_status, dict
        ) else {}
        state = str(status.get("status") or "disconnected")
        if state not in self._MCP_PILL_COLORS:
            state = "disconnected"
        pill = self._mcp_pills.get("gmail")
        if pill is not None:
            self._set_mcp_pill(pill, state)
        btn = self._mcp_buttons.get("gmail")
        if btn is not None:
            btn.setText(
                i18n.t("mcp.disconnect")
                if state == "connected"
                else (
                    i18n.t("mcp.status_connecting")
                    if state == "connecting"
                    else i18n.t("mcp.gmail_connect")
                )
            )
            btn.setEnabled(state != "connecting" and not self._gmail_rest_oauth_busy)
            error = str(status.get("error") or "").strip()
            btn.setToolTip(error if state == "failed" else "")
        self._update_gmail_rest_account_label()
        self._update_gmail_rest_capability_label()
        self._update_gmail_rest_upgrade_button()

    def _update_gmail_rest_account_label(self) -> None:
        label = self._gmail_rest_account_labels.get("gmail")
        if label is None:
            return
        status = self._gmail_rest_status if isinstance(
            self._gmail_rest_status, dict
        ) else {}
        state = str(status.get("status") or "disconnected")
        email = str(status.get("emailAddress") or "").strip()
        error = str(status.get("error") or "").strip()
        if state == "connected" and email:
            label.setText(i18n.t("mcp.gmail_account", email=email))
        elif state == "failed" and error:
            label.setText(i18n.t("mcp.gmail_failed", error=error))
        else:
            label.setText(i18n.t("mcp.gmail_hint"))

    def _update_gmail_rest_capability_label(self) -> None:
        label = self._gmail_rest_capability_labels.get("gmail")
        if label is None:
            return
        status = self._gmail_rest_status if isinstance(
            self._gmail_rest_status, dict
        ) else {}
        state = str(status.get("status") or "disconnected")
        capabilities = status.get("capabilities")
        capabilities = capabilities if isinstance(capabilities, dict) else {}
        compose_enabled = bool(
            capabilities.get("compose") or status.get("composeEnabled")
        )
        modify_enabled = bool(
            capabilities.get("modify") or status.get("modifyEnabled")
        )
        if state == "connected" and modify_enabled:
            label.setText(i18n.t("mcp.gmail_cap_modify"))
        elif state == "connected" and compose_enabled:
            label.setText(i18n.t("mcp.gmail_cap_compose"))
        elif state == "connected":
            label.setText(i18n.t("mcp.gmail_cap_readonly"))
        else:
            label.setText(i18n.t("mcp.gmail_cap_disconnected"))

        badge = self._gmail_rest_capability_badges.get("gmail")
        if badge is not None:
            if state == "connected" and modify_enabled:
                badge.setText(i18n.t("mcp.badge_modify"))
            elif state == "connected" and compose_enabled:
                badge.setText(i18n.t("mcp.badge_compose"))
            else:
                badge.setText(i18n.t("mcp.badge_readonly"))

    def _update_gmail_rest_upgrade_button(self) -> None:
        btn = self._gmail_rest_upgrade_buttons.get("gmail")
        if btn is None:
            return
        info_badge = self._gmail_rest_upgrade_info_badges.get("gmail")
        status = self._gmail_rest_status if isinstance(
            self._gmail_rest_status, dict
        ) else {}
        state = str(status.get("status") or "disconnected")
        capabilities = status.get("capabilities")
        capabilities = capabilities if isinstance(capabilities, dict) else {}
        compose_required = bool(
            capabilities.get("composeUpgradeRequired")
            or status.get("composeUpgradeRequired")
        )
        modify_required = bool(
            capabilities.get("modifyUpgradeRequired")
            or status.get("modifyUpgradeRequired")
        )
        show_compose = state == "connected" and compose_required
        show_modify = state == "connected" and modify_required
        show = show_compose or show_modify
        btn.setText(i18n.t("mcp.gmail_upgrade"))
        btn.setToolTip(i18n.t("mcp.gmail_upgrade_hint") if show else "")
        btn.setVisible(show)
        btn.setEnabled(show and not self._gmail_rest_oauth_busy)
        if info_badge is not None:
            info_badge.setVisible(show)

    def _on_gmail_rest_toggle(self, entry: dict) -> None:
        if not self._is_gmail_rest_entry(entry):
            return
        status = self._gmail_rest_status if isinstance(
            self._gmail_rest_status, dict
        ) else {}
        if self._gmail_rest_oauth_busy or status.get("status") == "connecting":
            return
        if status.get("status") == "connected":
            self._on_gmail_rest_disconnect()
        else:
            self._on_gmail_rest_connect()

    def _on_gmail_rest_upgrade_permissions(self, _checked: bool = False) -> None:
        if self._gmail_rest_oauth_busy:
            return
        try:
            self._save_gmail_rest_client_from_fields()
        except (ValueError, OSError) as exc:
            self._apply_gmail_rest_status({
                "status": "failed",
                "connected": False,
                "emailAddress": None,
                "error": i18n.t("settings.storage_failed" if isinstance(exc, OSError) else "mcp.gmail_client_required"),
            })
            return
        self._gmail_rest_oauth_busy = True
        self._apply_gmail_rest_status({
            "status": "connecting",
            "connected": False,
            "emailAddress": None,
            "error": "",
        })

        def _bg():
            try:
                from osia.tools.gmail import (
                    gmail_upgrade_modify_permissions,
                )
                gmail_upgrade_modify_permissions()
                status = self._gmail_rest_status_after_oauth()
                caps = status.get("capabilities")
                caps = caps if isinstance(caps, dict) else {}
                has_modify = bool(caps.get("modify") or status.get("modifyEnabled"))
                if not status.get("connected") or not has_modify:
                    status = {
                        "status": "failed",
                        "connected": False,
                        "emailAddress": None,
                        "error": i18n.t("mcp.gmail_upgrade_failed"),
                    }
            except Exception:
                try:
                    status = self._gmail_rest_status_after_oauth()
                except Exception:
                    status = {}
                caps = status.get("capabilities") if isinstance(status, dict) else {}
                caps = caps if isinstance(caps, dict) else {}
                has_modify = bool(caps.get("modify") or status.get("modifyEnabled"))
                if (
                    not isinstance(status, dict)
                    or not status.get("connected")
                    or not has_modify
                ):
                    status = {
                        "status": "failed",
                        "connected": False,
                        "emailAddress": None,
                        "error": i18n.t("mcp.gmail_upgrade_failed"),
                    }
            if not isinstance(status, dict):
                status = {}
            status["_oauthFlowDone"] = True
            self._gmail_rest_status_ready.emit(status)

        threading.Thread(
            target=_bg,
            name="osia-gmail-rest-elevate",
            daemon=True,
        ).start()

    def _on_gmail_rest_connect(self) -> None:
        if self._gmail_rest_oauth_busy:
            return
        try:
            self._save_gmail_rest_client_from_fields()
        except (ValueError, OSError) as exc:
            self._apply_gmail_rest_status({
                "status": "failed",
                "connected": False,
                "emailAddress": None,
                "error": i18n.t("settings.storage_failed" if isinstance(exc, OSError) else "mcp.gmail_client_required"),
            })
            return
        self._gmail_rest_oauth_busy = True
        self._apply_gmail_rest_status({
            "status": "connecting",
            "connected": False,
            "emailAddress": None,
            "error": "",
        })

        def _bg():
            try:
                from osia.tools.gmail import (
                    gmail_connect,
                )
                gmail_connect()
                status = self._gmail_rest_status_after_oauth()
                if not status.get("connected") and not status.get("error"):
                    status = {
                        "status": "failed",
                        "connected": False,
                        "emailAddress": None,
                        "error": i18n.t("mcp.gmail_oauth_failed"),
                    }
            except Exception:
                status = {
                    "status": "failed",
                    "connected": False,
                    "emailAddress": None,
                    "error": i18n.t("mcp.gmail_oauth_failed"),
                }
            if not isinstance(status, dict):
                status = {}
            status["_oauthFlowDone"] = True
            self._gmail_rest_status_ready.emit(status)

        threading.Thread(
            target=_bg, name="osia-gmail-rest-connect", daemon=True
        ).start()

    def _on_gmail_rest_disconnect(self) -> None:
        self._apply_gmail_rest_status({
            "status": "connecting",
            "connected": False,
            "emailAddress": None,
            "error": "",
        })

        def _bg():
            try:
                from osia.tools.gmail import gmail_disconnect
                gmail_disconnect()
                status = {
                    "status": "disconnected",
                    "connected": False,
                    "emailAddress": None,
                    "error": "",
                }
            except Exception:
                status = {
                    "status": "failed",
                    "connected": False,
                    "emailAddress": None,
                    "error": i18n.t("mcp.gmail_disconnect_failed"),
                }
            self._gmail_rest_status_ready.emit(status)

        threading.Thread(
            target=_bg, name="osia-gmail-rest-disconnect", daemon=True
        ).start()

    def _on_mcp_toggle(self, entry: dict) -> None:
        sid = entry["id"]
        try:
            from osia.mcp_client import get_manager
            status = get_manager().status(sid)
        except Exception:
            status = "disconnected"
        if status == "connected":
            self._on_mcp_disconnect(sid)
        else:
            self._on_mcp_connect(entry)

    def _on_mcp_connect(self, entry: dict) -> None:
        connect_cfg, persist_cfg, token, client_id, client_secret = self._mcp_build_connect_cfg(entry)
        if connect_cfg is None:
            return
        sid = entry["id"]
        try:
            with settings_transaction():
                # Keep credentials private. A failed credential write must
                # never turn on a new connector with an old or missing key.
                if entry.get("auth_type") == "token" and sid in self._mcp_token_inputs:
                    set_mcp_token(sid, token)
                if entry.get("oauth_no_dcr") and sid in self._mcp_client_id_inputs:
                    with edit_oauth_entry(sid) as blob:
                        current = blob.get("static_client")
                        sc = dict(current) if isinstance(current, dict) else {}
                        sc["client_id"] = client_id
                        if client_secret:
                            sc["client_secret"] = client_secret
                        else:
                            sc.pop("client_secret", None)
                        blob["static_client"] = sc
                self._mcp_upsert_server(persist_cfg)
        except (OSError, ValueError):
            pill = self._mcp_pills.get(sid)
            if pill is not None:
                self._set_mcp_pill(pill, "failed")
                pill.setToolTip(i18n.t("settings.storage_failed"))
            return
        if sid in self._mcp_pills:
            self._mcp_pills[sid].setToolTip("")
        # Optimistic, immediate feedback; the timer settles it on the real status
        # (~60 ticks ≈ 72s cap, comfortably past the manager's ~45s connect
        # timeout, after which status resolves to connected/failed).
        self._mcp_pending[sid] = ("connecting", {"connected", "failed"}, 50)
        if sid in self._mcp_pills:
            self._set_mcp_pill(self._mcp_pills[sid], "connecting")

        def _bg():
            status = "failed"
            try:
                from osia.mcp_client import get_manager
                status = get_manager().connect(connect_cfg)
            except Exception:
                pass
            # Phase 1 (direction A): mirror a successful connect to the mobile WS
            # server so connected phones repaint to the true PC state. Fired from
            # THIS background thread (never the Qt main thread), AFTER the manager
            # resolves — for OAuth the SDK has already persisted the fresh token to
            # disk by the time connect() returns CONNECTED, so the server
            # reconnects that id headlessly (no browser). Gated on a real
            # "connected" so a failed handshake never tells mobile "connected".
            if status == "connected":
                try:
                    from osia.main import _notify_mobile_mcp_sync
                    _notify_mobile_mcp_sync(sid, "connect")
                except Exception:
                    pass
        threading.Thread(target=_bg, name="osia-mcp-connect", daemon=True).start()

    def _on_mcp_disconnect(self, server_id: str) -> None:
        self._mcp_set_enabled(server_id, False)
        # Overwrites any prior (connect) pending for this id — the latest user
        # action wins; the disconnect bg thread drives the manager to the
        # terminal state the resolve set waits for.
        self._mcp_pending[server_id] = ("disconnected", {"disconnected", "failed"}, 25)
        if server_id in self._mcp_pills:
            self._set_mcp_pill(self._mcp_pills[server_id], "disconnected")

        def _bg():
            try:
                from osia.mcp_client import get_manager
                get_manager().disconnect(server_id)
            except Exception:
                pass
            # Phase 1 (direction A): mirror the disconnect to the mobile WS server
            # so phones repaint. Unconditional — disconnect is idempotent on the
            # server (a no-op when it never had this id connected). Best-effort,
            # silent no-op when the server is down. From this bg thread only.
            try:
                from osia.main import _notify_mobile_mcp_sync
                _notify_mobile_mcp_sync(server_id, "disconnect")
            except Exception:
                pass
        threading.Thread(target=_bg, name="osia-mcp-disconnect", daemon=True).start()

    def _on_mcp_cancel(self, entry: dict) -> None:
        """WOR-97: abort an in-flight OAuth login. The Cancel control is visible
        only while the pill is "connecting" (see _refresh_mcp_status), and only
        for OAuth connectors. A LOOPBACK (PC-initiated) login runs in THIS
        desktop manager → cancel it directly; a TUNNEL/PART-1 flow runs in the
        SERVER process (the desktop manager never had it CONNECTING) → bridge to
        the server's loopback /internal/mcp_oauth_cancel. Branch is chosen by the
        desktop manager's own status. Runs on a bg thread so the cancel (bounded
        ≤10s) never blocks the Qt UI thread."""
        sid = entry["id"]
        # Optimistic feedback (mirrors _on_mcp_disconnect): flip the pill toward
        # disconnected; the ~1.2s poll settles it on the real manager status. Hide
        # the Cancel button at once so a second click can't double-fire (harmless
        # anyway — cancel_pending / the route are both idempotent).
        self._mcp_pending[sid] = ("disconnected", {"disconnected", "failed"}, 25)
        if sid in self._mcp_pills:
            self._set_mcp_pill(self._mcp_pills[sid], "disconnected")
        if sid in self._mcp_cancel_buttons:
            self._mcp_cancel_buttons[sid].setVisible(False)

        def _bg():
            try:
                from osia.mcp_client import get_manager
                mgr = get_manager()
                # The desktop manager owns a loopback (PC-initiated) login → cancel
                # it directly. Otherwise it's a server-process tunnel flow → POST
                # the loopback bridge so the server cancels it.
                if mgr.status(sid) == "connecting":
                    mgr.cancel_pending(sid)
                else:
                    from osia.main import request_oauth_cancel
                    request_oauth_cancel(sid)
            except Exception:
                pass
        threading.Thread(
            target=_bg, name="osia-mcp-oauth-cancel", daemon=True
        ).start()

    def _on_mcp_switch_account(self, entry: dict) -> None:
        """WOR-98: switch the account on a CONNECTED OAuth connector. The control
        is visible only while the pill is "connected" (see _refresh_mcp_status) and
        only for OAuth connectors. Unlike a plain Disconnect (which KEEPS the token
        for a silent reconnect), this REVOKES the grant (RFC 7009) AND forgets the
        DCR client so the next Connect re-runs DCR + a fresh login — a clean slate
        for a different account. Does NOT auto-reconnect.

        Mirrors _on_mcp_disconnect/_on_mcp_cancel: persist enabled=False so the
        reconcile daemon won't reconnect, flip the pill + hide the button on the Qt
        UI thread, then do the bounded network work on a daemon bg thread. The
        revoke (RFC 7009) + forget (delete_mcp_oauth) are done IN-PROCESS here — like
        _on_mcp_disconnect / _on_mcp_remove_custom keep their core teardown local —
        so the clean slate holds even when the mobile server process is down. The bg
        thread then ALSO posts the /internal/mcp_oauth_switch bridge (best-effort) so
        the server tears down its OWN mirrored/tunnel session and repaints connected
        phones; that POST is now redundant for the revoke+forget (the shared
        oauth_tokens.json is already cleared), so a down server no longer defeats the
        feature. disconnect() is idempotent (a no-op when the manager doesn't own the
        id)."""
        sid = entry["id"]
        # Authoritative intent: enabled=False so the ~3s desktop reconcile daemon
        # won't reconnect this id after the teardown (mirrors _on_mcp_disconnect).
        self._mcp_set_enabled(sid, False)
        # Optimistic feedback: flip the pill toward disconnected (the ~1.2s poll
        # settles it on the real manager status) and hide the button at once so a
        # second click can't double-fire (harmless anyway — the route is idempotent).
        self._mcp_pending[sid] = ("disconnected", {"disconnected", "failed"}, 25)
        if sid in self._mcp_pills:
            self._set_mcp_pill(self._mcp_pills[sid], "disconnected")
        if sid in self._mcp_switch_buttons:
            self._mcp_switch_buttons[sid].setVisible(False)

        url = str(entry.get("url") or "").strip()

        def _bg():
            # Drop the desktop manager's own (loopback) session first; idempotent
            # no-op for a tunnel connector the desktop manager never owned.
            try:
                from osia.mcp_client import get_manager
                get_manager().disconnect(sid)
            except Exception:
                pass
            # AUTHORITATIVE revoke + forget done IN-PROCESS (mirrors how
            # _on_mcp_disconnect / _on_mcp_remove_custom keep their core teardown
            # local): the mobile server (:8975/:8765) is a SEPARATE process and may
            # be down while this GUI is up, so doing the clean-slate here guarantees
            # the next Connect re-runs DCR + a fresh login regardless. Order is
            # critical — revoke reads the token BEFORE delete_mcp_oauth removes the
            # whole blob (token + DCR client). Both best-effort; revoke_oauth_token
            # never raises and never logs token values. delete_mcp_oauth /
            # oauth_tokens.json are shared with the server via CONFIG_DIR, so the
            # server's mirror below sees the deletion (its own revoke/delete then
            # no-op, harmlessly idempotent).
            try:
                import asyncio
                from osia.mcp_client.oauth import revoke_oauth_token
                asyncio.run(revoke_oauth_token(sid, url))
            except Exception:
                pass
            try:
                delete_mcp_oauth(sid)
            except Exception:
                pass
            # Mirror to the server (best-effort): tear down ITS own (mirrored or
            # tunnel) session for this id and repaint every connected phone to
            # disconnected. The revoke+forget above already secured the clean slate,
            # so a server that is down no longer defeats the feature.
            try:
                from osia.main import request_oauth_switch
                request_oauth_switch(sid)
            except Exception:
                pass
        threading.Thread(
            target=_bg, name="osia-mcp-oauth-switch", daemon=True
        ).start()

    def _on_mcp_remove_custom(self, server_id: str) -> None:
        self._on_mcp_disconnect(server_id)
        self._mcp_remove_saved(server_id)
        try:
            delete_mcp_token(server_id)
            # WOR-44 Phase 5 (5-oauth-a): also drop any stored OAuth blob so a
            # removed server leaves no orphaned secret behind (mirrors the token
            # cleanup; a plain disconnect intentionally KEEPS the blob for silent
            # reconnect — only an explicit removal clears it).
            delete_mcp_oauth(server_id)
        except Exception:
            pass
        self._mcp_pending.pop(server_id, None)
        self._render_mcp()

    def _on_mcp_add_custom(self) -> None:
        dlg = _McpCustomDialog(self, anchor=self._mcp_add_btn)
        if not dlg.exec() or not dlg.result_cfg:
            return
        from osia.mcp_client.custom import save_custom_server
        try:
            self._mcp_selected_id = save_custom_server(dlg.result_cfg, dlg.result_token)
        except (OSError, ValueError):
            QMessageBox.warning(self, i18n.t("mcp.custom_title"), i18n.t("mcp.err_save"))
            return
        self._render_mcp()

    def _refresh_mcp_status(self) -> None:
        if self._mcp_combo.isVisible() and hasattr(self, "_mcp_custom_ids"):
            custom_ids = {s["id"] for s in self._mcp_saved_servers() if s.get("custom")}
            if custom_ids != self._mcp_custom_ids:
                self._render_mcp()
                return
        if not getattr(self, "_mcp_pills", None):
            return
        try:
            from osia.mcp_client import get_manager
            snap = get_manager().servers()
        except Exception:
            snap = {}
        for sid, pill in self._mcp_pills.items():
            entry = self._mcp_entries.get(sid) or {}
            if self._is_gmail_rest_entry(entry):
                self._refresh_gmail_rest_status()
                self._update_gmail_rest_widgets()
                continue
            info = snap.get(sid, {}) if isinstance(snap, dict) else {}
            ms = info.get("status", "disconnected")
            err = info.get("error", "")
            pend = self._mcp_pending.get(sid)
            if pend:
                visual, resolve, ticks = pend
                ticks -= 1
                if ms in resolve or ticks <= 0:
                    self._mcp_pending.pop(sid, None)
                    state = ms
                else:
                    self._mcp_pending[sid] = (visual, resolve, ticks)
                    state = visual
            else:
                state = ms
            self._set_mcp_pill(pill, state)
            btn = self._mcp_buttons.get(sid)
            if btn is not None:
                # Keep the OAuth-specific connect label when disconnected (the
                # card built it as "Connect with OAuth"); the poll would
                # otherwise revert it to the generic "Connect".
                connect_label = (
                    i18n.t("mcp.connect_oauth")
                    if entry.get("auth_type") == "oauth"
                    else i18n.t("mcp.connect")
                )
                btn.setText(
                    i18n.t("mcp.disconnect") if state == "connected"
                    else connect_label
                )
                btn.setToolTip(err if (state == "failed" and err) else "")
            # WOR-97: surface the OAuth Cancel control ONLY while connecting.
            cancel_btn = self._mcp_cancel_buttons.get(sid)
            if cancel_btn is not None:
                cancel_btn.setVisible(state == "connecting")
            # WOR-98: surface the OAuth "Switch account" control ONLY while
            # connected (mutually exclusive with Cancel, which is connecting-only).
            switch_btn = self._mcp_switch_buttons.get(sid)
            if switch_btn is not None:
                switch_btn.setVisible(state == "connected")

    # ── API key fallback hierarchy ──────────────────────────────────────────
    # A dropdown of configured providers; picking one opens a dark popover
    # (_ApiKeyFallbackDialog) with an ordered list of masked key inputs —
    # key1 = primary, the rest tried in order on a 429/auth error before the AI
    # Task Hierarchy switches models. Persisted as ``api_key_fallbacks`` in
    # settings.json. See OSIAAgent.set_model/_activate_next_api_key/run().

    def _build_apikeys_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._apikeys_title = QLabel(i18n.t("settings.api_keys"))
        self._apikeys_title.setObjectName("sectionTitle")
        self._apikeys_title.setWordWrap(True)
        self._apikeys_sub = QLabel(i18n.t("settings.api_keys_sub"))
        self._apikeys_sub.setObjectName("sectionSub")
        self._apikeys_sub.setWordWrap(True)
        l.addWidget(self._apikeys_title)
        l.addWidget(self._apikeys_sub)
        self._apikeys_desc = QLabel(i18n.t("settings.api_keys_desc"))
        self._apikeys_desc.setObjectName("sectionDesc")
        self._apikeys_desc.setWordWrap(True)
        l.addWidget(self._apikeys_desc)

        self._apikeys_combo = QComboBox()
        self._apikeys_combo.setObjectName("voiceCombo")
        # ``activated`` fires on user selection (even re-picking the same item),
        # unlike ``currentIndexChanged`` — so the popover reopens every time.
        self._apikeys_combo.activated.connect(self._on_apikeys_provider_activated)
        l.addWidget(self._apikeys_combo)

        self._apikeys_hint = QLabel(i18n.t("api_keys.no_providers"))
        self._apikeys_hint.setObjectName("providerSub")
        self._apikeys_hint.setWordWrap(True)
        l.addWidget(self._apikeys_hint)

        self._refresh_apikeys_providers()
        return wrap

    def _apikeys_provider_chain(self, provider: str) -> list:
        """The saved api_key_fallbacks list for a provider (blanks dropped)."""
        fallbacks = get_setting("api_key_fallbacks", {}) or {}
        return [k for k in (fallbacks.get(provider) or [])
                if isinstance(k, str) and k.strip()]

    def _refresh_apikeys_providers(self) -> None:
        """Rebuild the provider dropdown from the currently configured providers
        (those with a saved key or an existing fallback list). The leading
        placeholder keeps the combo in a neutral state; each provider item shows
        its configured key count."""
        combo = getattr(self, "_apikeys_combo", None)
        if combo is None:
            return
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(i18n.t("api_keys.select_provider"), None)
        keys = load_api_keys()
        count = 0
        for provider in self._AI_PROVIDER_ORDER:
            chain = self._apikeys_provider_chain(provider)
            if not keys.get(provider) and not chain:
                continue
            name = PROVIDERS.get(provider, {}).get("name", provider)
            label = f"{name}  ·  {len(chain)}" if chain else name
            combo.addItem(label, provider)
            count += 1
        combo.setCurrentIndex(0)
        combo.blockSignals(False)
        if hasattr(self, "_apikeys_hint"):
            self._apikeys_hint.setVisible(count == 0)

    def _on_apikeys_provider_activated(self, _index: int) -> None:
        provider = self._apikeys_combo.currentData()
        if not provider:
            return
        name = PROVIDERS.get(provider, {}).get("name", provider)
        keys = self._apikeys_provider_chain(provider)
        dlg = _ApiKeyFallbackDialog(self, provider, name, keys,
                                    anchor=self._apikeys_combo)
        dlg.exec()
        # Refresh the per-provider key counts after a save or cancellation and
        # reset the combo to its neutral placeholder.
        self._refresh_apikeys_providers()

    # ── Mobile connection (pairing token) ──────────────────────────────────

    def _build_legal_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        layout = QVBoxLayout(wrap)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        self._legal_title = QLabel(i18n.t("settings.legal"))
        self._legal_title.setObjectName("sectionTitle")
        self._legal_title.setWordWrap(True)
        self._legal_sub = QLabel(i18n.t("settings.legal_sub"))
        self._legal_sub.setObjectName("sectionSub")
        self._legal_sub.setWordWrap(True)
        self._legal_desc = QLabel(i18n.t("settings.legal_desc"))
        self._legal_desc.setObjectName("sectionDesc")
        self._legal_desc.setWordWrap(True)
        self._legal_terms_version = QLabel(
            i18n.t("legal.terms_version", version=legal.TERMS_VERSION)
        )
        self._legal_terms_version.setWordWrap(True)
        self._legal_privacy_version = QLabel(
            i18n.t("legal.privacy_version", version=legal.PRIVACY_VERSION)
        )
        self._legal_privacy_version.setWordWrap(True)
        self._legal_effective_year = QLabel(
            i18n.t("legal.updated_date", date=legal.LAST_UPDATED)
        )
        self._legal_effective_year.setWordWrap(True)
        self._legal_contact = QLabel(
            i18n.t("legal.contact", email=legal.PUBLIC_CONTACT_EMAIL)
        )
        self._legal_contact.setWordWrap(True)
        self._legal_governing_law = QLabel(i18n.t("legal.governing_law"))
        self._legal_governing_law.setWordWrap(True)
        layout.addWidget(self._legal_title)
        layout.addWidget(self._legal_sub)
        layout.addWidget(self._legal_desc)
        layout.addWidget(self._legal_terms_version)
        layout.addWidget(self._legal_privacy_version)
        layout.addWidget(self._legal_effective_year)
        layout.addWidget(self._legal_contact)
        layout.addWidget(self._legal_governing_law)

        self._legal_terms_btn = QPushButton(i18n.t("legal.open_terms"))
        self._legal_terms_btn.setObjectName("ghostBtn")
        self._legal_terms_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._legal_terms_btn.clicked.connect(
            lambda: legal.open_online_document("terms", i18n.get_language())
        )
        self._legal_privacy_btn = QPushButton(i18n.t("legal.open_privacy"))
        self._legal_privacy_btn.setObjectName("ghostBtn")
        self._legal_privacy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._legal_privacy_btn.clicked.connect(
            lambda: legal.open_online_document("privacy", i18n.get_language())
        )
        self._legal_notice_btn = QPushButton(i18n.t("legal.open_notice"))
        self._legal_notice_btn.setObjectName("ghostBtn")
        self._legal_notice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._legal_notice_btn.clicked.connect(
            lambda: legal.open_online_document("legalNotice", i18n.get_language())
        )
        layout.addWidget(self._legal_terms_btn)
        layout.addWidget(self._legal_privacy_btn)
        layout.addWidget(self._legal_notice_btn)
        return wrap

    def _build_donation_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        layout = QVBoxLayout(wrap)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        self._donation_title = QLabel(i18n.t("settings.donation_title"))
        self._donation_title.setObjectName("sectionTitle")
        self._donation_title.setWordWrap(True)
        self._donation_desc = QLabel(i18n.t("settings.donation_desc"))
        self._donation_desc.setObjectName("sectionDesc")
        self._donation_desc.setWordWrap(True)
        self._donation_btn = QPushButton(i18n.t("settings.donation_button"))
        self._donation_btn.setObjectName("ghostBtn")
        self._donation_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._donation_btn.clicked.connect(
            lambda: webbrowser.open(
                "https://osia.space/fr/donate" if i18n.get_language() == "fr"
                else "https://osia.space/donate"
            )
        )
        layout.addWidget(self._donation_title)
        layout.addWidget(self._donation_desc)
        layout.addWidget(self._donation_btn)
        return wrap

    def _build_mobile_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._mobile_title = QLabel(i18n.t("settings.mobile"))
        self._mobile_title.setObjectName("sectionTitle")
        self._mobile_title.setWordWrap(True)
        self._mobile_sub = QLabel(i18n.t("settings.mobile_sub"))
        self._mobile_sub.setObjectName("sectionSub")
        self._mobile_sub.setWordWrap(True)
        l.addWidget(self._mobile_title)
        l.addWidget(self._mobile_sub)
        self._mobile_desc = QLabel(i18n.t("settings.mobile_desc"))
        self._mobile_desc.setObjectName("sectionDesc")
        self._mobile_desc.setWordWrap(True)
        l.addWidget(self._mobile_desc)

        token_row = QHBoxLayout()
        token_row.setSpacing(8)
        self._mobile_token_label = QLabel(i18n.t("settings.mobile_token"))
        self._mobile_token_label.setObjectName("fieldLabel")
        self._mobile_token_label.setMinimumWidth(60)
        self._mobile_token_label.setWordWrap(True)
        self._token_mask_label = QLabel(_mask_token(""))
        self._token_mask_label.setObjectName("tokenMask")
        self._token_mask_label.setWordWrap(True)
        self._token_mask_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.NoTextInteraction
        )
        self._mobile_show_btn = QPushButton(i18n.t("settings.show"))
        self._mobile_show_btn.setObjectName("ghostBtn")
        self._mobile_show_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mobile_show_btn.clicked.connect(self._on_show_token)
        self._mobile_qr_btn = QPushButton(i18n.t("settings.show_qr"))
        self._mobile_qr_btn.setObjectName("ghostBtn")
        self._mobile_qr_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mobile_qr_btn.clicked.connect(self._on_show_qr)
        self._mobile_regen_btn = QPushButton(i18n.t("settings.regenerate"))
        self._mobile_regen_btn.setObjectName("ghostBtn")
        self._mobile_regen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mobile_regen_btn.clicked.connect(self._on_regenerate_token)
        # WOR-48 P3 — the token line and its two action buttons used to share
        # one row whose minimum (~650px incl. the unbreakable 20-char monospace
        # token) clipped even the WIDE master-detail viewport. The buttons now
        # sit on their own line below. Same widgets, same handlers — layout only.
        token_row.addWidget(self._mobile_token_label)
        token_row.addWidget(self._token_mask_label, 1)
        l.addLayout(token_row)

        token_btn_row = QHBoxLayout()
        token_btn_row.setSpacing(8)
        token_btn_row.addWidget(self._mobile_show_btn)
        token_btn_row.addWidget(self._mobile_qr_btn)
        token_btn_row.addWidget(self._mobile_regen_btn)
        token_btn_row.addStretch(1)
        l.addLayout(token_btn_row)

        self._mobile_warn = QLabel(i18n.t("settings.mobile_token_warning"))
        self._mobile_warn.setObjectName("warnLabel")
        self._mobile_warn.setWordWrap(True)
        l.addWidget(self._mobile_warn)

        return wrap

    # ── Section 1: AI providers (text / chat models) ───────────────────────

    def _build_ai_providers_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._ai_title = QLabel(i18n.t("settings.ai_providers"))
        self._ai_title.setObjectName("sectionTitle")
        self._ai_title.setWordWrap(True)
        self._ai_sub = QLabel(i18n.t("settings.ai_providers_sub"))
        self._ai_sub.setObjectName("sectionSub")
        self._ai_sub.setWordWrap(True)
        l.addWidget(self._ai_title)
        l.addWidget(self._ai_sub)
        self._ai_desc = QLabel(i18n.t("settings.ai_providers_desc"))
        self._ai_desc.setObjectName("sectionDesc")
        self._ai_desc.setWordWrap(True)
        l.addWidget(self._ai_desc)

        # Compact "Choose provider" dropdown: this is settings navigation only.
        # The ChatGPT account is a distinct UI entry and remains independent of
        # the existing OpenAI API-key provider and the effective runtime route.
        sel_row = QHBoxLayout()
        self._ai_prov_label = QLabel(i18n.t("settings.choose_provider"))
        self._ai_prov_label.setObjectName("fieldLabel")
        self._ai_prov_label.setMinimumWidth(96)
        self._ai_prov_label.setWordWrap(True)
        self._ai_provider_combo = QComboBox()
        self._ai_provider_combo.setObjectName("voiceCombo")
        self._ai_provider_combo.addItem(
            i18n.t("chatgpt_account.title"), "chatgpt_account"
        )
        for provider in (*self._AI_PROVIDER_ORDER, *LOCAL_PROVIDERS):
            self._ai_provider_combo.addItem(
                "Claude API" if provider == "anthropic" else PROVIDERS[provider]["name"], provider,
            )
        sel_row.addWidget(self._ai_prov_label)
        sel_row.addWidget(self._ai_provider_combo, 1)
        l.addLayout(sel_row)

        # Provider-style ChatGPT account surface. It is shown only when its
        # dedicated settings-navigation entry is selected.
        self._chatgpt_card = QFrame()
        self._chatgpt_card.setObjectName("providerCard")
        self._chatgpt_card.setProperty("settingsEntry", "chatgpt_account")
        account_l = QVBoxLayout(self._chatgpt_card)
        account_l.setContentsMargins(12, 10, 12, 10)
        account_l.setSpacing(7)

        account_head = QHBoxLayout()
        account_head.setSpacing(7)
        self._chatgpt_name = QLabel(i18n.t("chatgpt_account.title"))
        self._chatgpt_name.setObjectName("providerName")
        self._chatgpt_name.setWordWrap(True)
        self._chatgpt_status = QLabel(i18n.t("chatgpt_account.checking"))
        self._chatgpt_status.setObjectName("providerSub")
        self._chatgpt_status.setWordWrap(True)
        account_head.addWidget(self._chatgpt_name)
        account_head.addStretch(1)
        account_head.addWidget(self._chatgpt_status)
        self._chatgpt_info_btn = _FocusTooltipButton("i")
        self._chatgpt_info_btn.setObjectName("infoBadge")
        self._chatgpt_info_btn.setFixedSize(18, 18)
        self._chatgpt_info_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._chatgpt_info_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._set_chatgpt_info_text()
        account_head.addWidget(self._chatgpt_info_btn)
        account_l.addLayout(account_head)

        self._chatgpt_account_detail = QLabel("")
        self._chatgpt_account_detail.setObjectName("providerSub")
        self._chatgpt_account_detail.setWordWrap(True)
        self._chatgpt_account_detail.setVisible(False)
        account_l.addWidget(self._chatgpt_account_detail)

        self._chatgpt_usage = QLabel("")
        self._chatgpt_usage.setObjectName("providerSub")
        self._chatgpt_usage.setWordWrap(True)
        self._chatgpt_usage.setVisible(False)
        account_l.addWidget(self._chatgpt_usage)

        account_actions = QHBoxLayout()
        account_actions.setSpacing(7)
        self._chatgpt_connect_btn = QPushButton(i18n.t("chatgpt_account.connect"))
        self._chatgpt_connect_btn.setObjectName("ghostBtn")
        self._chatgpt_connect_btn.clicked.connect(self._on_chatgpt_connect)
        self._chatgpt_cancel_btn = QPushButton(i18n.t("chatgpt_account.cancel"))
        self._chatgpt_cancel_btn.setObjectName("ghostBtn")
        self._chatgpt_cancel_btn.clicked.connect(self._on_chatgpt_cancel)
        self._chatgpt_disconnect_btn = QPushButton(i18n.t("chatgpt_account.disconnect"))
        self._chatgpt_disconnect_btn.setObjectName("ghostBtn")
        self._chatgpt_disconnect_btn.clicked.connect(self._on_chatgpt_disconnect)
        self._chatgpt_retry_btn = QPushButton(i18n.t("chatgpt_account.retry"))
        self._chatgpt_retry_btn.setObjectName("ghostBtn")
        self._chatgpt_retry_btn.clicked.connect(self._on_chatgpt_retry)
        for button in (
            self._chatgpt_connect_btn, self._chatgpt_cancel_btn,
            self._chatgpt_disconnect_btn, self._chatgpt_retry_btn,
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            account_actions.addWidget(button)
        account_actions.addStretch(1)
        account_l.addLayout(account_actions)
        l.addWidget(self._chatgpt_card)

        self._set_chatgpt_ui_state("checking")

        # One configuration card per API provider. Each card carries its own
        # "Configurer une clé API" + Naviguer row, key input and Save button
        # (with the green flash) — see _ProviderCard. Only the selected
        # provider's card is shown; the rest stay hidden.
        for provider in self._AI_PROVIDER_ORDER:
            card = _ProviderCard(provider)
            card.saved.connect(self._on_provider_saved)
            card.setVisible(False)
            l.addWidget(card)
            self._provider_cards[provider] = card

        # Ollama is keyless — its "card" is an info-only row, revealed the same
        # way when Ollama is the chosen provider.
        self._ollama_row = QFrame()
        self._ollama_row.setObjectName("providerCard")
        self._ollama_row.setVisible(False)
        ol = QVBoxLayout(self._ollama_row)
        ol.setContentsMargins(12, 10, 12, 10)
        olh = QHBoxLayout()
        olh.setSpacing(8)
        self._local_provider_name = QLabel()
        self._local_provider_name.setObjectName("providerName")
        self._local_provider_name.setWordWrap(True)
        olh.addWidget(self._local_provider_name)
        olh.addStretch()
        self._ollama_tag = QLabel(i18n.t("provider.no_key_required"))
        self._ollama_tag.setObjectName("providerSub")
        self._ollama_tag.setWordWrap(True)
        i18n.add_listener(
            lambda: self._ollama_tag.setText(i18n.t("provider.no_key_required"))
        )
        olh.addWidget(self._ollama_tag)
        ol.addLayout(olh)
        l.addWidget(self._ollama_row)

        # Wire the authoritative Chat provider selector and reveal its card.
        self._ai_provider_combo.currentIndexChanged.connect(
            self._on_ai_provider_changed
        )
        self._on_ai_provider_changed(self._ai_provider_combo.currentIndex())

        return wrap

    def _set_chatgpt_ui_state(self, state: str) -> None:
        connecting = state in {"connecting", "waiting"}
        connected = state == "connected"
        checking = state == "checking"
        self._chatgpt_status.setVisible(state != "disconnected")
        if not connected:
            self._chatgpt_account_detail.setVisible(False)
            self._chatgpt_usage.setVisible(False)
        self._chatgpt_connect_btn.setVisible(state == "disconnected")
        self._chatgpt_cancel_btn.setVisible(connecting)
        self._chatgpt_disconnect_btn.setVisible(connected)
        self._chatgpt_retry_btn.setVisible(state == "error")
        if checking:
            self._chatgpt_status.setText(i18n.t("chatgpt_account.checking"))
        elif state == "connecting":
            self._chatgpt_status.setText(i18n.t("chatgpt_account.connecting"))
        elif state == "waiting":
            self._chatgpt_status.setText(i18n.t("chatgpt_account.waiting"))
        elif connected:
            self._chatgpt_status.setText("✓ " + i18n.t("chatgpt_account.connected"))
        elif state == "disconnected":
            self._chatgpt_status.setText(i18n.t("chatgpt_account.disconnected"))
        for button in (
            self._chatgpt_connect_btn, self._chatgpt_disconnect_btn,
            self._chatgpt_retry_btn,
        ):
            button.setEnabled(not self._chatgpt_action_busy and not checking)

    def _set_chatgpt_info_text(self) -> None:
        tooltip = i18n.t("chatgpt_account.info_tooltip")
        self._chatgpt_info_btn.setToolTip(tooltip)
        self._chatgpt_info_btn.setAccessibleName(
            i18n.t("chatgpt_account.info_accessible")
        )
        self._chatgpt_info_btn.setAccessibleDescription(tooltip)

    @staticmethod
    def _chatgpt_status_with_usage(provider) -> dict:
        status = provider.status(refresh_models=True)
        if not status.get("connected"):
            return status
        selected = str(status.get("selectedModel") or "").strip()
        if selected and not str(get_setting("chatgpt_account_model", "") or "").strip():
            # Initialize a first selection only. Discovery must never overwrite
            # an explicit model, including one no longer in the current catalog.
            try:
                provider.set_selected_model(selected)
            except Exception:
                # The catalog may have changed between status() and this write.
                # Keep the valid snapshot visible; the next async refresh retries.
                pass
        try:
            payload = provider.rate_limits()
            from osia.chatgpt_account.rate_limits import quota_windows

            status = dict(status)
            status["quotaWindows"] = quota_windows(payload)
        except Exception:
            pass
        return status

    def _refresh_chatgpt_usage_text(self) -> None:
        status = self._chatgpt_last_status or {}
        parts = []
        for window in status.get("quotaWindows") or []:
            if not isinstance(window, dict):
                continue
            label = str(window.get("label") or "").strip()
            remaining = window.get("remainingPercent")
            if (
                not label
                or not isinstance(remaining, int)
                or isinstance(remaining, bool)
                or not 0 <= remaining <= 100
            ):
                continue
            if label.endswith("Weekly"):
                label = label[:-len("Weekly")] + i18n.t(
                    "chatgpt_account.quota_weekly"
                )
            parts.append(
                i18n.t(
                    "chatgpt_account.quota_remaining",
                    label=label,
                    percent=remaining,
                )
            )
        text = " · ".join(parts)
        self._chatgpt_usage.setText(text)
        self._chatgpt_usage.setVisible(bool(text and status.get("connected")))

    def _probe_chatgpt_account(self, force: bool = False) -> None:
        now = datetime.now()
        if self._chatgpt_action_busy:
            if force:
                self._chatgpt_refresh_pending = True
            return
        if (
            not force
            and self._chatgpt_last_status is not None
            and now - self._chatgpt_last_probe < self._CHATGPT_STATUS_TTL
        ):
            return
        if self._chatgpt_probe_busy:
            if force:
                self._chatgpt_request_generation += 1
                self._chatgpt_refresh_pending = True
            return

        self._chatgpt_probe_busy = True
        self._chatgpt_request_generation += 1
        generation = self._chatgpt_request_generation
        self._chatgpt_active_probe_generation = generation
        if self._chatgpt_last_status is None:
            self._set_chatgpt_ui_state("checking")

        def worker():
            try:
                from osia.chatgpt_account.provider import get_account_provider
                status = self._chatgpt_status_with_usage(get_account_provider())
            except Exception:
                status = {
                    "available": False, "runtimeAvailable": False,
                    "connected": False, "models": [], "error": "runtime_missing",
                }
            status = dict(status)
            status["_osiaRequestGeneration"] = generation
            status["_osiaRequestKind"] = "probe"
            try:
                self._chatgpt_status_ready.emit(status)
            except RuntimeError:
                # The Settings panel may have been destroyed during shutdown.
                pass

        threading.Thread(
            target=worker, name="osia-chatgpt-status", daemon=True
        ).start()

    def _restore_chatgpt_retry_view(self, *, clear: bool = False) -> None:
        state = self._chatgpt_retry_view_state
        if state is None:
            return
        row, scroll_value = state
        # Keep the retry action's saved viewport only while the user is still
        # viewing that category. A delayed login result must not switch sections
        # or reapply an old offset after the user has navigated elsewhere.
        if self._settings_nav.currentRow() == row:
            self._settings_scroll.verticalScrollBar().setValue(scroll_value)
        if clear:
            self._chatgpt_retry_view_state = None

    def _configure_chatgpt_file_watcher(self) -> None:
        """Watch the shared Codex home for cross-process account changes."""
        try:
            from osia.chatgpt_account.provider import get_account_provider

            client = get_account_provider().client
            home = Path(client.home_dir)
            auth_file = home / "auth.json"
            paths = [path for path in (home, auth_file) if path.exists()]
            if not paths:
                parent = Path(client.base_dir)
                while not parent.exists() and parent != parent.parent:
                    parent = parent.parent
                if parent.exists():
                    paths = [parent]
            current = set(
                self._chatgpt_file_watcher.files()
                + self._chatgpt_file_watcher.directories()
            )
            wanted = {str(path) for path in paths}
            stale = list(current - wanted)
            if stale:
                self._chatgpt_file_watcher.removePaths(stale)
            missing = list(wanted - current)
            if missing:
                self._chatgpt_file_watcher.addPaths(missing)
        except Exception:
            pass

    @Slot(str)
    def _on_chatgpt_auth_storage_changed(self, _path: str) -> None:
        self._configure_chatgpt_file_watcher()
        self._probe_chatgpt_account(force=True)

    @Slot(dict)
    def _apply_chatgpt_status(self, status: dict) -> None:
        status = dict(status or {})
        logout_failed = bool(status.pop("_osiaLogoutFailed", False))
        generation = status.pop("_osiaRequestGeneration", None)
        request_kind = status.pop("_osiaRequestKind", None)
        if generation is not None and generation != self._chatgpt_request_generation:
            if (
                request_kind == "probe"
                and generation == self._chatgpt_active_probe_generation
            ):
                self._chatgpt_probe_busy = False
                self._chatgpt_active_probe_generation = None
            if (
                self._chatgpt_refresh_pending
                and not self._chatgpt_probe_busy
                and not self._chatgpt_action_busy
            ):
                self._chatgpt_refresh_pending = False
                QTimer.singleShot(0, self, lambda: self._probe_chatgpt_account(force=True))
            return

        if request_kind == "probe":
            self._chatgpt_probe_busy = False
            self._chatgpt_active_probe_generation = None
        elif request_kind == "action":
            self._chatgpt_action_busy = False
        else:
            self._chatgpt_probe_busy = False
            self._chatgpt_action_busy = False
        self._chatgpt_refresh_pending = False
        self._chatgpt_last_probe = datetime.now()
        self._chatgpt_last_status = status
        self._refresh_chatgpt_usage_text()
        connected = bool(status.get("connected"))
        available = bool(status.get("available"))
        error = str(status.get("error") or "")

        if connected:
            account = status.get("account") if isinstance(status.get("account"), dict) else {}
            details = []
            if account.get("email"):
                details.append(str(account["email"]))
            if account.get("planType") and account.get("planType") != "unknown":
                details.append(str(account["planType"]).replace("_", " ").title())
            self._chatgpt_account_detail.setText(" · ".join(details))
            self._chatgpt_account_detail.setVisible(bool(details))
            if available:
                self._set_chatgpt_ui_state("connected")
                if logout_failed:
                    self._chatgpt_status.setText(i18n.t("chatgpt_account.disconnect_failed"))
            else:
                self._chatgpt_status.setText(i18n.t("chatgpt_account.error"))
                self._set_chatgpt_ui_state("error")
        elif error == "disconnected":
            self._chatgpt_account_detail.setVisible(False)
            self._set_chatgpt_ui_state("disconnected")
        else:
            self._chatgpt_account_detail.setVisible(False)
            if error == "runtime_missing":
                key = "chatgpt_account.runtime_missing"
            elif error == "runtime_incompatible":
                key = "chatgpt_account.runtime_incompatible"
            elif error == "isolation_failed":
                key = "chatgpt_account.isolation_error"
            elif error == "browser_failed":
                key = "chatgpt_account.browser_failed"
            elif error == "startup_failed":
                key = "chatgpt_account.runtime_start_failed"
            elif error in {"login_failed", "login_timeout", "login_invalid"}:
                key = "chatgpt_account.login_failed"
            else:
                key = "chatgpt_account.error"
            self._chatgpt_status.setText(i18n.t(key))
            self._set_chatgpt_ui_state("error")

        if hasattr(self, "_hier_values"):
            self._render_hier_category("heavy")
            self._render_hier_category("medium")
        if hasattr(self, "_cron_host"):
            self._refresh_cron_models()
        self._restore_chatgpt_retry_view(clear=True)
        self.chatgpt_status_changed.emit(dict(self._chatgpt_last_status))

    def _on_chatgpt_connect(self) -> None:
        self._start_chatgpt_login(reset_stale=False)

    def _on_chatgpt_retry(self) -> None:
        if self._chatgpt_action_busy:
            return
        self._chatgpt_retry_view_state = (
            self._settings_nav.currentRow(),
            self._settings_scroll.verticalScrollBar().value(),
        )
        if self._chatgpt_retry_btn.hasFocus():
            self._chatgpt_info_btn.setFocus(Qt.FocusReason.OtherFocusReason)
        self._start_chatgpt_login(reset_stale=True)

    def _start_chatgpt_login(self, *, reset_stale: bool) -> None:
        if self._chatgpt_action_busy:
            return
        self._chatgpt_action_busy = True
        self._chatgpt_last_probe = datetime.min
        self._chatgpt_request_generation += 1
        generation = self._chatgpt_request_generation
        self._set_chatgpt_ui_state("connecting")
        if self._chatgpt_retry_view_state is not None:
            QTimer.singleShot(0, self, self._restore_chatgpt_retry_view)

        def worker():
            try:
                from osia.chatgpt_account.provider import get_account_provider
                provider = get_account_provider()
                if reset_stale:
                    provider.reset_login()
                login = provider.begin_login()
                auth_url = str(login.get("authUrl") or "")
                try:
                    browser_opened = bool(auth_url and webbrowser.open(auth_url, new=2))
                except Exception:
                    browser_opened = False
                if not browser_opened:
                    try:
                        provider.cancel_login()
                    except Exception:
                        pass
                    raise RuntimeError("browser_failed")
                self._chatgpt_login_ready.emit({
                    "state": "waiting",
                    "_osiaRequestGeneration": generation,
                })
                provider.wait_for_login(login["loginId"], timeout=300.0)
                status = self._chatgpt_status_with_usage(provider)
            except Exception as exc:
                category = (
                    "browser_failed"
                    if str(exc) == "browser_failed"
                    else str(getattr(exc, "category", "login_failed"))
                )
                status = {
                    "available": False,
                    "runtimeAvailable": category not in {
                        "runtime_missing", "runtime_incompatible", "startup_failed",
                    },
                    "connected": False, "models": [],
                    "error": "disconnected" if category == "login_cancelled" else "login_failed",
                }
                if category != "login_cancelled":
                    status["error"] = category
            status = dict(status)
            status["_osiaRequestGeneration"] = generation
            status["_osiaRequestKind"] = "action"
            self._chatgpt_status_ready.emit(status)

        threading.Thread(
            target=worker, name="osia-chatgpt-login", daemon=True
        ).start()

    @Slot(dict)
    def _apply_chatgpt_login_action(self, action: dict) -> None:
        if (
            action.get("_osiaRequestGeneration") == self._chatgpt_request_generation
            and action.get("state") == "waiting"
            and self._chatgpt_action_busy
        ):
            self._set_chatgpt_ui_state("waiting")

    def _on_chatgpt_cancel(self) -> None:
        if not self._chatgpt_action_busy:
            return
        self._chatgpt_last_probe = datetime.min
        self._chatgpt_request_generation += 1
        generation = self._chatgpt_request_generation

        def worker():
            try:
                from osia.chatgpt_account.provider import get_account_provider
                get_account_provider().cancel_login()
            except Exception:
                pass
            self._chatgpt_status_ready.emit({
                "available": False, "runtimeAvailable": True,
                "connected": False, "models": [], "error": "disconnected",
                "_osiaRequestGeneration": generation,
                "_osiaRequestKind": "action",
            })

        threading.Thread(
            target=worker, name="osia-chatgpt-login-cancel", daemon=True
        ).start()

    def _on_chatgpt_disconnect(self) -> None:
        if self._chatgpt_action_busy:
            return
        self._chatgpt_action_busy = True
        self._chatgpt_last_probe = datetime.min
        self._chatgpt_request_generation += 1
        generation = self._chatgpt_request_generation
        self._set_chatgpt_ui_state("checking")

        def worker():
            logout_failed = False
            try:
                from osia.chatgpt_account.provider import get_account_provider
                provider = get_account_provider()
                try:
                    provider.logout()
                except Exception:
                    logout_failed = True
                # Project the observed account state after the RPC, including
                # failures. An exception is not evidence of disconnection.
                status = self._chatgpt_status_with_usage(provider)
            except Exception:
                logout_failed = True
                status = {
                    "available": False, "runtimeAvailable": False,
                    "connected": False, "models": [], "error": "provider_error",
                }
            self._chatgpt_status_ready.emit({
                **status,
                "_osiaLogoutFailed": logout_failed,
                "_osiaRequestGeneration": generation,
                "_osiaRequestKind": "action",
            })

        threading.Thread(
            target=worker, name="osia-chatgpt-logout", daemon=True
        ).start()

    def _on_ai_provider_changed(self, _idx: int) -> None:
        provider = self._ai_provider_combo.currentData()
        changed = provider != getattr(self, "_displayed_ai_provider", None)
        if changed:
            self._detail_transition.capture()
        self._chatgpt_card.setVisible(provider == "chatgpt_account")
        for p, card in self._provider_cards.items():
            card.setVisible(p == provider)
        if provider in LOCAL_PROVIDERS:
            self._local_provider_name.setText(PROVIDERS[provider]["name"])
        self._ollama_row.setVisible(provider in LOCAL_PROVIDERS)
        self._displayed_ai_provider = provider
        if changed:
            self._detail_transition.start()


    # ── State load / save ─────────────────────────────────────────────────

    def _load_state(self) -> None:
        self._sync_all_cards_keys()
        self._sync_theme_buttons()

        settings = load_settings()


        lang = settings.get("language", i18n.DEFAULT_LANG) or i18n.DEFAULT_LANG
        self._language_combo.blockSignals(True)
        for i in range(self._language_combo.count()):
            if self._language_combo.itemData(i) == lang:
                self._language_combo.setCurrentIndex(i)
                break
        self._language_combo.blockSignals(False)

        # Time format (12h / 24h)
        tf = settings.get("time_format", "24h") or "24h"
        self._timefmt_combo.blockSignals(True)
        for i in range(self._timefmt_combo.count()):
            if self._timefmt_combo.itemData(i) == tf:
                self._timefmt_combo.setCurrentIndex(i)
                break
        self._timefmt_combo.blockSignals(False)

        # Floating capsule (WOR-22) — visibility from settings, autostart from
        # the actual autostart entry so the toggle mirrors reality.
        self._show_capsule_toggle.blockSignals(True)
        self._show_capsule_toggle.setChecked(
            bool(settings.get("show_capsule", True)))
        self._show_capsule_toggle.blockSignals(False)
        self._autostart_toggle.blockSignals(True)
        self._autostart_toggle.setChecked(autostart_enabled())
        self._autostart_toggle.blockSignals(False)

        # Voice (TTS)
        self._desktop_speech_toggle.blockSignals(True)
        self._desktop_speech_toggle.setChecked(
            settings.get("desktop_speech_enabled", False) is True)
        self._desktop_speech_toggle.blockSignals(False)
        provider = settings.get("tts_provider", "local") or "local"
        voice = settings.get("tts_voice")
        self._tts_provider_combo.blockSignals(True)
        for i in range(self._tts_provider_combo.count()):
            if self._tts_provider_combo.itemData(i) == provider:
                self._tts_provider_combo.setCurrentIndex(i)
                break
        self._tts_provider_combo.blockSignals(False)
        self._populate_voice_combo(provider, voice)

        from osia.voice.wake import verifier_available
        wake_available = verifier_available()
        self._wake_word_toggle.blockSignals(True)
        self._wake_word_toggle.setChecked(wake_available and bool(settings.get("wake_word_enabled")))
        self._wake_word_toggle.setEnabled(wake_available)
        self._wake_word_toggle.blockSignals(False)

        # Whisper (STT)
        stt_provider = settings.get("stt_provider", "local") or "local"
        self._stt_provider_combo.blockSignals(True)
        for i in range(self._stt_provider_combo.count()):
            if self._stt_provider_combo.itemData(i) == stt_provider:
                self._stt_provider_combo.setCurrentIndex(i)
                break
        self._stt_provider_combo.blockSignals(False)
        self._populate_stt_model_combo(stt_provider, self._stt_selected_model(settings, stt_provider))

        # Whisper fallback provider + its model sub-option
        stt_fallback = settings.get("stt_fallback_provider", "local") or "local"
        self._stt_fallback_combo.blockSignals(True)
        for i in range(self._stt_fallback_combo.count()):
            if self._stt_fallback_combo.itemData(i) == stt_fallback:
                self._stt_fallback_combo.setCurrentIndex(i)
                break
        self._stt_fallback_combo.blockSignals(False)
        self._populate_stt_fallback_model_combo(
            stt_fallback, self._stt_selected_model(settings, stt_fallback)
        )


        # AI task hierarchy (Bloc 3) — rebuild both fallback-chain editors.
        hierarchy = settings.get("ai_hierarchy", {}) or {}
        self._hier_values = {
            "heavy": [v for v in (hierarchy.get("heavy") or [])
                      if isinstance(v, str) and v],
            "medium": [v for v in (hierarchy.get("medium") or [])
                       if isinstance(v, str) and v],
        }
        self._render_hier_category("heavy")
        self._render_hier_category("medium")
        self._hier_enabled_toggle.blockSignals(True)
        self._hier_enabled_toggle.setChecked(
            bool(settings.get("ai_hierarchy_enabled", False)))
        self._hier_enabled_toggle.blockSignals(False)

        # Live API (Bloc 4) — provider selector, its model sub-option, master
        # toggle, and the collapsed/expanded state of the body.
        liveapi_provider = settings.get("liveapi_provider", "google") or "google"
        # Coerce a stale / hand-edited provider that's no longer offered back to
        # a known one so the combo, model list and visible key card stay in sync.
        if liveapi_provider not in self._LIVEAPI_PROVIDER_ORDER:
            liveapi_provider = "google"
        self._liveapi_provider_combo.blockSignals(True)
        for i in range(self._liveapi_provider_combo.count()):
            if self._liveapi_provider_combo.itemData(i) == liveapi_provider:
                self._liveapi_provider_combo.setCurrentIndex(i)
                break
        self._liveapi_provider_combo.blockSignals(False)
        self._populate_liveapi_provider(
            liveapi_provider, settings.get("liveapi_model")
        )
        self._liveapi_enabled_toggle.blockSignals(True)
        self._liveapi_enabled_toggle.setChecked(
            self._LIVEAPI_AVAILABLE
            and bool(settings.get("liveapi_enabled", False))
        )
        self._liveapi_enabled_toggle.blockSignals(False)
        self._liveapi_enabled_toggle.setEnabled(self._LIVEAPI_AVAILABLE)
        self._apply_liveapi_visibility()

        # Scheduled tasks (Bloc 5) — rebuild the cron job editor.
        from osia import scheduled_tasks

        cron_jobs = settings.get("cron_jobs", []) or []
        if not isinstance(cron_jobs, list):
            cron_jobs = []
        self._cron_jobs_revision = scheduled_tasks.cron_jobs_revision(cron_jobs)
        self._cron_jobs = []
        for j in cron_jobs:
            if not isinstance(j, dict):
                continue
            entry = dict(j)
            entry.update({
                "task": str(j.get("task", "")),
                "schedule": str(j.get("schedule", "")),
                "enabled": bool(j.get("enabled", False)),
                "conversation_id": j.get("conversation_id") or None,
            })
            self._cron_jobs.append(entry)
        self._render_cron()

        # MCP / Connectors (WOR-44) — rebuild the catalog + custom server cards
        # from the saved list, then paint each pill with the manager's live
        # status (so a connection persists visually across reopen).
        self._render_mcp()
        self._refresh_memory_entries()

        # Heartbeat (Bloc 5) — master toggle, interval, per-metric checks.
        self._hb_enabled_toggle.blockSignals(True)
        self._hb_enabled_toggle.setChecked(
            bool(settings.get("heartbeat_enabled", False)))
        self._hb_enabled_toggle.blockSignals(False)
        interval = settings.get("heartbeat_interval_minutes", 5) or 5
        self._hb_interval_input.blockSignals(True)
        self._hb_interval_input.setText(str(interval))
        self._hb_interval_input.blockSignals(False)
        hb_checks = settings.get("heartbeat_checks", {}) or {}
        for name, toggle in self._hb_check_toggles.items():
            cfg = hb_checks.get(name) or {}
            toggle.blockSignals(True)
            toggle.setChecked(bool(cfg.get("enabled", False)))
            toggle.blockSignals(False)
            thr = self._hb_threshold_inputs.get(name)
            if thr is not None:
                thr.blockSignals(True)
                thr.setText(str(cfg.get(
                    "threshold", self._HB_DEFAULT_THRESHOLDS.get(name, 0))))
                thr.blockSignals(False)
        self._apply_heartbeat_visibility()

        # API key fallback hierarchy — rebuild the provider dropdown (configured
        # providers can change as keys are added/removed elsewhere). The keys
        # themselves live behind the per-provider popover, not in this panel.
        self._refresh_apikeys_providers()

        # Mobile token (masked)
        self._mobile_token = load_mobile_token()
        self._update_token_mask()
        self._state_loaded_at = datetime.now()

    @staticmethod
    def _stt_selected_model(settings: dict, provider: str) -> str | None:
        if provider == "groq":
            return settings.get("stt_groq_model")
        return settings.get("stt_local_model")

    def _sync_all_cards_keys(self) -> None:
        """Push the saved keys into every provider card across both the AI and
        Voice sections so duplicate (openai/google) cards stay in sync."""
        keys = load_api_keys()
        for provider, card in self._provider_cards.items():
            card.set_key(keys.get(provider, ""))
        for provider, card in self._tts_cards.items():
            card.set_key(keys.get(provider, ""))
        # Live API cards are keyed by Live-API provider but reuse the matching
        # AI provider's stored key.
        for live_provider, card in self._liveapi_cards.items():
            key_provider = self._LIVEAPI_KEY_PROVIDER.get(live_provider, live_provider)
            card.set_key(keys.get(key_provider, ""))

    def _populate_voice_combo(self, provider: str, selected: str | None) -> None:
        combo = self._tts_voice_combo
        combo.blockSignals(True)
        combo.clear()
        if provider == "openai":
            for v in self._openai_voices:
                combo.addItem(v, v)
        elif provider == "google":
            for label, v in self._google_voices:
                combo.addItem(label, v)
        if selected:
            for i in range(combo.count()):
                if combo.itemData(i) == selected:
                    combo.setCurrentIndex(i)
                    break
        combo.blockSignals(False)
        self._tts_voice_row.setVisible(provider != "local")
        # Reveal only the chosen provider's config: the Kokoro info row for the
        # local provider, or the matching cloud key card for openai/google.
        self._kokoro_row.setVisible(provider == "local")
        for p, card in self._tts_cards.items():
            card.setVisible(p == provider)

    def _populate_stt_model_combo(self, provider: str, selected: str | None) -> None:
        combo = self._stt_model_combo
        combo.blockSignals(True)
        combo.clear()
        is_groq = provider == "groq"
        if is_groq:
            # Groq Whisper runs server-side, so every size is always available.
            for label, value in self._STT_GROQ_MODELS:
                combo.addItem(label, value)
        else:
            # Local faster-whisper: only sizes downloaded to the HF hub cache can
            # actually be loaded. Offer the present ones; list the rest greyed
            # out and unselectable so they're discoverable but can't be chosen.
            downloaded = _downloaded_whisper_models()
            for label, value in self._STT_LOCAL_MODELS:
                if value in downloaded:
                    combo.addItem(label, value)
                else:
                    combo.addItem(
                        i18n.t("stt.model_not_downloaded", name=label), value
                    )
                    combo.model().item(combo.count() - 1).setEnabled(False)
            # Never land the selection on a size that isn't downloaded.
            if selected not in downloaded:
                selected = next(
                    (v for _, v in self._STT_LOCAL_MODELS if v in downloaded), None
                )
        if selected:
            for i in range(combo.count()):
                if combo.itemData(i) == selected and combo.model().item(i).isEnabled():
                    combo.setCurrentIndex(i)
                    break
        combo.blockSignals(False)
        # The free-tier badge + Groq-key hint only apply to Groq Whisper.
        self._stt_groq_badge.setVisible(is_groq)
        self._stt_groq_hint.setVisible(is_groq)

    def _populate_stt_fallback_model_combo(self, fallback: str, selected: str | None) -> None:
        # The fallback's model sub-option mirrors the primary one: Groq model
        # ids when the fallback is Groq, downloaded faster-whisper sizes when
        # local. The whole row is hidden when the fallback is "None".
        self._stt_fallback_model_row.setVisible(fallback not in (None, "none"))
        if fallback in (None, "none"):
            return
        combo = self._stt_fallback_model_combo
        combo.blockSignals(True)
        combo.clear()
        if fallback == "groq":
            for label, value in self._STT_GROQ_MODELS:
                combo.addItem(label, value)
        else:
            downloaded = _downloaded_whisper_models()
            for label, value in self._STT_LOCAL_MODELS:
                if value in downloaded:
                    combo.addItem(label, value)
                else:
                    combo.addItem(
                        i18n.t("stt.model_not_downloaded", name=label), value
                    )
                    combo.model().item(combo.count() - 1).setEnabled(False)
            if selected not in downloaded:
                selected = next(
                    (v for _, v in self._STT_LOCAL_MODELS if v in downloaded), None
                )
        if selected:
            for i in range(combo.count()):
                if combo.itemData(i) == selected and combo.model().item(i).isEnabled():
                    combo.setCurrentIndex(i)
                    break
        combo.blockSignals(False)

    # ── Handlers ──────────────────────────────────────────────────────────

    def _on_desktop_speech_changed(self, _state) -> None:
        enabled = self._desktop_speech_toggle.isChecked()
        set_setting("desktop_speech_enabled", enabled)
        if not enabled:
            # Stop only audio, leaving the canonical Chat turn and text intact.
            from osia.voice.tts import stop as stop_tts

            stop_tts()

    def _on_tts_provider_changed(self, _idx: int) -> None:
        # A provider change must not let an already-queued response continue
        # with a mixture of old/new voices.  Import lazily so GUI startup keeps
        # the existing lightweight path.
        from osia.voice.tts import stop as stop_tts

        stop_tts()
        provider = self._tts_provider_combo.currentData()
        set_setting("tts_provider", provider)
        default_voice = self._provider_default_voice.get(provider)
        set_setting("tts_voice", default_voice)
        self._populate_voice_combo(provider, default_voice)

    def _on_tts_voice_changed(self, _idx: int) -> None:
        voice = self._tts_voice_combo.currentData()
        if voice:
            set_setting("tts_voice", voice)

    def _on_stt_provider_changed(self, _idx: int) -> None:
        provider = self._stt_provider_combo.currentData()
        if not provider:
            return
        set_setting("stt_provider", provider)
        selected = self._stt_selected_model(load_settings(), provider)
        self._populate_stt_model_combo(provider, selected)

    def _on_stt_model_changed(self, _idx: int) -> None:
        model = self._stt_model_combo.currentData()
        if not model:
            return
        provider = self._stt_provider_combo.currentData()
        key = "stt_groq_model" if provider == "groq" else "stt_local_model"
        set_setting(key, model)

    def _on_stt_fallback_changed(self, _idx: int) -> None:
        fallback = self._stt_fallback_combo.currentData()
        if not fallback:
            return
        set_setting("stt_fallback_provider", fallback)
        selected = self._stt_selected_model(load_settings(), fallback)
        self._populate_stt_fallback_model_combo(fallback, selected)

    def _on_stt_fallback_model_changed(self, _idx: int) -> None:
        model = self._stt_fallback_model_combo.currentData()
        if not model:
            return
        fallback = self._stt_fallback_combo.currentData()
        # Model size/id is a global per-provider setting, shared with the
        # primary selector when both point at the same engine.
        key = "stt_groq_model" if fallback == "groq" else "stt_local_model"
        set_setting(key, model)

    def _on_provider_saved(self, _provider: str) -> None:
        # Keep duplicate (openai/google) cards across sections in sync, then
        # notify the host that the key set changed.
        self._sync_all_cards_keys()
        self.api_keys_saved.emit(load_api_keys())
        # A newly-saved key can unlock a provider — refresh the task-hierarchy
        # dropdowns so its models become selectable without reopening settings.
        if hasattr(self, "_hier_hosts"):
            self._render_hier_category("heavy")
            self._render_hier_category("medium")

    # ── Mobile token ──────────────────────────────────────────────────────

    def _update_token_mask(self) -> None:
        self._token_mask_label.setText(_mask_token(self._mobile_token))

    def _on_show_token(self) -> None:
        self._mobile_token = load_mobile_token()
        self._update_token_mask()
        if not self._mobile_token:
            return
        self._show_token_popup(
            i18n.t("settings.mobile_token_current"), self._mobile_token
        )

    def _on_show_qr(self) -> None:
        self._mobile_token = load_mobile_token()
        self._update_token_mask()
        if not self._mobile_token:
            return
        dialog = _PairingQrDialog(
            self, self._mobile_token, anchor=self._mobile_qr_btn
        )
        dialog.exec()

    def _on_regenerate_token(self) -> None:
        self._mobile_token = regenerate_mobile_token()
        self._mobile_history.refresh()
        self._update_token_mask()
        # The server caches the token at import, so restart it now to pick up
        # the new value immediately. The phone still needs to re-pair — see the
        # mobile-reconnection warning below the token row.
        restart_service(STARTUP_SERVICES[0])
        self._show_token_popup(
            i18n.t("settings.mobile_token_new"), self._mobile_token
        )

    def _show_token_popup(self, title: str, token: str) -> None:
        dialog = _TokenDialog(self, title, token)
        dialog.exec()

    # ── Re-translation ────────────────────────────────────────────────────

    def _retranslate_sections(self) -> None:
        self._network_permissions.retranslate()
        self._mobile_history.retranslate()
        self._settings_title.setText(i18n.t("settings.title"))
        self._theme_title.setText(i18n.t("theme.section"))
        self._theme_sub.setText(i18n.t("theme.section_sub"))
        self._theme_desc.setText(i18n.t("theme.section_desc"))
        for key, button in self._theme_buttons.items():
            button.setText(i18n.t(PALETTES[key].name_key))

        self._capsule_title.setText(i18n.t("settings.capsule"))
        self._capsule_sub.setText(i18n.t("settings.capsule_sub"))
        self._capsule_desc.setText(i18n.t("settings.capsule_desc"))
        self._show_capsule_label.setText(i18n.t("settings.show_capsule"))
        shortcut_help = i18n.t("settings.osia_window_shortcut")
        self._capsule_shortcut.setToolTip(shortcut_help)
        self._capsule_shortcut.setAccessibleDescription(shortcut_help)
        self._autostart_label.setText(i18n.t("settings.autostart_gui"))
        self._restart_title.setText(i18n.t("settings.restart"))
        self._restart_sub.setText(i18n.t("settings.restart_sub"))
        self._restart_desc.setText(i18n.t("settings.restart_desc"))
        self._restart_btn.setText(i18n.t("settings.restart_button"))
        self._close_osia_btn.setText(i18n.t("settings.close_button"))
        self._close_osia_btn.setAccessibleName(self._close_osia_btn.text())
        if self._restart_status.isVisible() and self._power_status_key:
            self._restart_status.setText(i18n.t(self._power_status_key))
        self._guide_title.setText(i18n.t("settings.getting_started"))
        self._guide_sub.setText(i18n.t("settings.getting_started_sub"))
        self._guide_desc.setText(i18n.t("settings.getting_started_desc"))
        self._guide_btn.setText(i18n.t("settings.getting_started_button"))
        self._guide_btn.setAccessibleName(self._guide_btn.text())

        self._ai_title.setText(i18n.t("settings.ai_providers"))
        self._ai_sub.setText(i18n.t("settings.ai_providers_sub"))
        self._ai_desc.setText(i18n.t("settings.ai_providers_desc"))
        self._ai_prov_label.setText(i18n.t("settings.choose_provider"))
        self._chatgpt_name.setText(i18n.t("chatgpt_account.title"))
        for index in range(self._ai_provider_combo.count()):
            if self._ai_provider_combo.itemData(index) == "chatgpt_account":
                self._ai_provider_combo.setItemText(
                    index, i18n.t("chatgpt_account.title")
                )
                break
        self._set_chatgpt_info_text()
        self._refresh_chatgpt_usage_text()
        self._chatgpt_connect_btn.setText(i18n.t("chatgpt_account.connect"))
        self._chatgpt_cancel_btn.setText(i18n.t("chatgpt_account.cancel"))
        self._chatgpt_disconnect_btn.setText(i18n.t("chatgpt_account.disconnect"))
        self._chatgpt_retry_btn.setText(i18n.t("chatgpt_account.retry"))

        self._voice_title.setText(i18n.t("settings.voice_providers"))
        self._voice_sub.setText(i18n.t("settings.voice_providers_sub"))
        self._voice_desc.setText(i18n.t("settings.voice_providers_desc"))
        self._desktop_speech_label.setText(i18n.t("settings.desktop_speech_enabled"))
        self._desktop_speech_toggle.setAccessibleName(self._desktop_speech_label.text())
        self._desktop_speech_hint.setText(i18n.t("settings.desktop_speech_hint"))
        self._voice_prov_label.setText(i18n.t("settings.active_provider"))
        self._voice_voice_label.setText(i18n.t("settings.voice"))
        self._kokoro_tag.setText(i18n.t("tts.kokoro_desc"))
        self._tts_provider_combo.setItemText(0, i18n.t("tts.local_option"))

        self._wake_title.setText(i18n.t("settings.cat.wake"))
        self._wake_sub.setText(i18n.t("settings.wake_development"))
        self._wake_desc.setText(i18n.t("settings.wake_description"))
        self._wake_word_label.setText(i18n.t("settings.wake_word_enabled"))
        self._wake_word_toggle.setToolTip(
            i18n.t("settings.wake_word_enabled")
        )

        self._stt_title.setText(i18n.t("settings.whisper_providers"))
        self._stt_sub.setText(i18n.t("settings.whisper_providers_sub"))
        self._stt_desc.setText(i18n.t("settings.whisper_providers_desc"))
        self._stt_prov_label.setText(i18n.t("settings.active_provider"))
        self._stt_model_label.setText(i18n.t("settings.model"))
        self._stt_groq_hint.setText(i18n.t("stt.groq_hint"))
        self._stt_provider_combo.setItemText(0, i18n.t("stt.local_name"))
        self._stt_provider_combo.setItemText(1, i18n.t("stt.groq_name"))
        self._stt_fallback_label.setText(i18n.t("settings.fallback_provider"))
        self._stt_fallback_model_label.setText(i18n.t("settings.model"))
        self._stt_fallback_combo.setItemText(0, i18n.t("stt.local_name"))
        self._stt_fallback_combo.setItemText(1, i18n.t("stt.groq_name"))
        self._stt_fallback_combo.setItemText(2, i18n.t("stt.fallback_none"))

        self._liveapi_title.setText(i18n.t("settings.liveapi"))
        self._liveapi_sub.setText(i18n.t("settings.liveapi_sub"))
        self._liveapi_desc.setText(i18n.t("settings.liveapi_desc"))
        self._liveapi_enabled_label.setText(i18n.t("liveapi.enabled"))
        self._liveapi_soon.setText(i18n.t("liveapi.coming_soon"))
        self._liveapi_prov_label.setText(i18n.t("settings.active_provider"))
        self._liveapi_model_label.setText(i18n.t("settings.model"))
        self._liveapi_docs_btn.setText(i18n.t("provider.browse"))
        self._liveapi_notice.setText(i18n.t("liveapi.notice"))

        self._hier_title.setText(i18n.t("settings.ai_hierarchy"))
        self._hier_sub.setText(i18n.t("settings.ai_hierarchy_sub"))
        self._hier_desc.setText(i18n.t("settings.ai_hierarchy_desc"))
        self._hier_labels["heavy"].setText(i18n.t("settings.hierarchy_heavy"))
        self._hier_labels["medium"].setText(i18n.t("settings.hierarchy_medium"))
        self._hier_sublabels["heavy"].setText(i18n.t("settings.hierarchy_heavy_sub"))
        self._hier_sublabels["medium"].setText(i18n.t("settings.hierarchy_medium_sub"))
        self._hier_enabled_label.setText(i18n.t("hierarchy.enabled"))
        self._hier_save_notice.setText(i18n.t("hierarchy.save_failed"))
        for _btn in self._hier_add_btns.values():
            _btn.setText("＋ " + i18n.t("settings.hierarchy_add"))
        # Rebuild the rows so the "no models" placeholder re-translates too.
        self._render_hier_category("heavy")
        self._render_hier_category("medium")

        # Scheduled Tasks (Bloc 5) — rebuild rows so the mode combos and the
        # "no tasks" placeholder re-translate too.
        self._cron_title.setText(i18n.t("settings.cron"))
        self._cron_sub.setText(i18n.t("settings.cron_sub"))
        self._cron_sub.setToolTip(i18n.t("settings.cron_desc"))
        self._cron_add_btn.setText("＋ " + i18n.t("cron.add"))
        self._render_cron()

        # Heartbeat (Bloc 5)
        self._hb_title.setText(i18n.t("settings.heartbeat"))
        self._hb_sub.setText(i18n.t("settings.heartbeat_sub"))
        self._hb_desc.setText(i18n.t("settings.heartbeat_desc"))
        self._hb_enabled_label.setText(i18n.t("heartbeat.enabled"))
        self._hb_interval_label.setText(i18n.t("heartbeat.interval"))
        for _name, _label_key, _hint_key, _ht in self._HB_METRICS:
            self._hb_metric_labels[_name].setText(i18n.t(_label_key))
            self._hb_metric_hints[_name].setText(i18n.t(_hint_key))

        # API key fallback hierarchy — title/sub/hint + rebuild the dropdown so
        # the "Select a provider…" placeholder re-translates too.
        self._apikeys_title.setText(i18n.t("settings.api_keys"))
        self._apikeys_sub.setText(i18n.t("settings.api_keys_sub"))
        self._apikeys_desc.setText(i18n.t("settings.api_keys_desc"))
        self._apikeys_hint.setText(i18n.t("api_keys.no_providers"))
        self._refresh_apikeys_providers()

        self._mobile_title.setText(i18n.t("settings.mobile"))
        self._mobile_sub.setText(i18n.t("settings.mobile_sub"))
        self._mobile_desc.setText(i18n.t("settings.mobile_desc"))
        self._mobile_token_label.setText(i18n.t("settings.mobile_token"))
        self._mobile_show_btn.setText(i18n.t("settings.show"))
        self._mobile_qr_btn.setText(i18n.t("settings.show_qr"))
        self._mobile_regen_btn.setText(i18n.t("settings.regenerate"))
        self._mobile_warn.setText(i18n.t("settings.mobile_token_warning"))

        self._legal_title.setText(i18n.t("settings.legal"))
        self._legal_sub.setText(i18n.t("settings.legal_sub"))
        self._legal_desc.setText(i18n.t("settings.legal_desc"))
        self._legal_terms_version.setText(
            i18n.t("legal.terms_version", version=legal.TERMS_VERSION)
        )
        self._legal_privacy_version.setText(
            i18n.t("legal.privacy_version", version=legal.PRIVACY_VERSION)
        )
        self._legal_effective_year.setText(
            i18n.t("legal.updated_date", date=legal.LAST_UPDATED)
        )
        self._legal_contact.setText(
            i18n.t("legal.contact", email=legal.PUBLIC_CONTACT_EMAIL)
        )
        self._legal_governing_law.setText(i18n.t("legal.governing_law"))
        self._legal_terms_btn.setText(i18n.t("legal.open_terms"))
        self._legal_privacy_btn.setText(i18n.t("legal.open_privacy"))
        self._legal_notice_btn.setText(i18n.t("legal.open_notice"))

        self._donation_title.setText(i18n.t("settings.donation_title"))
        self._donation_desc.setText(i18n.t("settings.donation_desc"))
        self._donation_btn.setText(i18n.t("settings.donation_button"))

        self._memory_title.setText(i18n.t("settings.memory_sub"))
        self._memory_desc.setText(i18n.t("settings.memory_desc"))
        self._memory_add_btn.setText(i18n.t("settings.memory.add"))
        self._memory_search.setPlaceholderText(i18n.t("settings.memory.search"))
        self._memory_search.setAccessibleName(self._memory_search.placeholderText())
        self._memory_more.setText(i18n.t("settings.memory.more"))
        self._memory_refresh_btn.setText(i18n.t("settings.memory_refresh"))
        self._memory_clear_btn.setText(i18n.t("settings.memory_clear_all"))
        self._memory_message("")
        self._memory_revision = None
        self._refresh_memory_entries()

        # Startup section (autostart services)
        self._startup_title.setText(i18n.t("settings.startup"))
        self._startup_sub.setText(i18n.t("settings.startup_sub"))
        self._startup_desc.setText(i18n.t("settings.startup_desc"))
        for _label, _label_key in self._startup_labels:
            _label.setText(i18n.t(_label_key))

        # MCP / Connectors — section chrome + add button, then rebuild the cards
        # so every per-card string (descriptors, status pills, Connect/Disconnect,
        # field labels) re-translates with the new language.
        self._mcp_title.setText(i18n.t("settings.mcp"))
        self._mcp_sub.setText(i18n.t("settings.mcp_sub"))
        self._mcp_desc.setText(i18n.t("settings.mcp_desc"))
        self._mcp_select_label.setText(i18n.t("mcp.select_label"))
        self._mcp_add_btn.setAccessibleName(i18n.t("mcp.add_custom"))
        self._mcp_add_btn.setToolTip(i18n.t("mcp.add_custom"))
        self._render_mcp()

    def _retranslate_nav(self) -> None:
        """Re-render the master-detail category-nav labels after a language
        change. The QStackedWidget pages stay put; only the QListWidget row text
        is refreshed from the i18n keys captured in ``self._settings_pages``.
        """
        for _row, (_key, _sections) in enumerate(self._settings_pages):
            item = self._settings_nav.item(_row)
            if item is not None:
                item.setText(i18n.t(_key))
                item.setToolTip(item.text())
        current = self._settings_nav.currentItem()
        if current is not None:
            self._settings_category_title.setText(current.text())
        self._settings_nav.setAccessibleName(i18n.t("settings.title"))

    def _on_startup_toggle_changed(self, unit: str, toggle: OsiaSwitch) -> None:
        if self._startup_refresh_guard or unit in self._startup_changes:
            return
        checked = toggle.isChecked()
        if checked and unit == "osia-server.service" and windows_store.is_store_install():
            from osia.gui.network_permissions import request_mobile_permission
            # Turning the feature back on is an explicit opportunity to reconsider.
            if not request_mobile_permission(self, review=not windows_store.mobile_network_allowed()):
                self._startup_refresh_guard = True
                toggle.setChecked(False)
                self._startup_refresh_guard = False
                return
        op = enable_service if checked else disable_service
        self._startup_changes.add(unit)
        # An in-flight probe may have read the state before this change.
        self._startup_probe_stale = self._startup_probe_busy
        toggle.setEnabled(False)

        def _change_service() -> None:
            try:
                ok = bool(op(unit))
            except Exception as exc:
                print(f"[OSIA] Startup service change failed: {type(exc).__name__}")
                ok = False
            try:
                self._startup_change_finished.emit(unit, checked, ok)
            except RuntimeError:
                pass  # The panel was disposed before the worker finished.

        try:
            threading.Thread(
                target=_change_service, name="osia-startup-service-change", daemon=True,
            ).start()
        except RuntimeError:
            self._apply_startup_change(unit, checked, False)

    @Slot(str, bool, bool)
    def _apply_startup_change(self, unit: str, checked: bool, ok: bool) -> None:
        self._startup_changes.discard(unit)
        for row_unit, _dot, toggle in self._startup_rows:
            if row_unit != unit:
                continue
            if not ok:
                self._startup_refresh_guard = True
                toggle.setChecked(not checked)
                self._startup_refresh_guard = False
            toggle.setEnabled(True)
            break
        self._refresh_startup_status(force=True)

    def _refresh_startup_status(self, force: bool = False) -> None:
        """Probe each startup service OFF the UI thread.

        ``get_service_status`` / ``is_service_enabled`` shell out to ``tasklist``
        and open a socket to the mobile-server port; on Windows those can take
        ~1s each and were called twice per row, freezing the settings panel for
        ~2s on every open and again every 5s via the refresh timer. Run them on a
        daemon thread and apply the result on the GUI thread via a queued signal
        (WOR perf fix). A guard prevents overlapping probes from stacking up.
        """
        if self._startup_probe_busy or self._startup_changes:
            if force:
                self._startup_refresh_pending = True
            return
        if (
            not force
            and datetime.now() - self._startup_last_probe < self._STARTUP_STATUS_TTL
        ):
            return
        units = [unit for unit, _dot, _toggle in self._startup_rows]
        if not units:
            return
        self._startup_probe_busy = True
        self._startup_refresh_pending = False

        def _probe():
            results = []
            for unit in units:
                try:
                    state = get_service_status(unit)
                    enabled = is_service_enabled(unit)
                except Exception:
                    state, enabled = "error", False
                results.append((unit, state, enabled))
            try:
                self._startup_status_ready.emit(results)
            except RuntimeError:
                pass  # The panel was disposed before the probe finished.

        try:
            threading.Thread(target=_probe, daemon=True).start()
        except RuntimeError:
            self._startup_probe_busy = False

    @Slot(list)
    def _apply_startup_status(self, results: list) -> None:
        """Apply background startup-status probe results on the GUI thread."""
        self._startup_probe_busy = False
        if self._startup_refresh_pending:
            self._startup_refresh_pending = False
            QTimer.singleShot(
                0, self, lambda: self._refresh_startup_status(force=True)
            )
        if self._startup_probe_stale:
            self._startup_probe_stale = False
            return
        self._startup_last_probe = datetime.now()
        status = {unit: (state, enabled) for (unit, state, enabled) in results}
        self._startup_refresh_guard = True
        for unit, dot, toggle in self._startup_rows:
            if unit not in status:
                continue
            state, enabled = status[unit]
            if dot.property("state") != state:
                dot.setProperty("state", state)
                dot.style().unpolish(dot)
                dot.style().polish(dot)
            if toggle.isChecked() != enabled:
                toggle.setChecked(enabled)
        self._startup_refresh_guard = False

    # ── Visibility hooks ──────────────────────────────────────────────────

    def _apply_local_models_snapshot(self) -> None:
        """Repaint local-model consumers after the worker publishes its cache."""
        if hasattr(self, "_hier_values"):
            self._render_hier_category("heavy")
            self._render_hier_category("medium")
        if hasattr(self, "_cron_host"):
            self._refresh_cron_models()

    def _schedule_state_refresh_if_stale(self) -> None:
        if (
            datetime.now() - self._state_loaded_at < self._SETTINGS_STATE_TTL
            or self._state_refresh_scheduled
        ):
            return
        self._state_refresh_scheduled = True
        # Let Qt paint the already-cached page before rebuilding stale controls.
        QTimer.singleShot(50, self, self._refresh_scheduled_state)

    def _refresh_scheduled_state(self) -> None:
        self._state_refresh_scheduled = False
        if not self.isVisible():
            return
        with perf_timer("settings.deferred: _load_state"):
            self._load_state()

    def showEvent(self, event):
        super().showEvent(event)
        self._schedule_state_refresh_if_stale()
        self._watch_memory()
        self._watch_cron_settings()
        # Lazy, asynchronous account discovery: constructing OSIA never starts
        # Codex, and opening Settings remains responsive when it is unavailable.
        # Queue the thread starts behind the show event.  The probes themselves
        # remain off-thread; a zero-delay callback also prevents an unrelated
        # delayed probe from racing a Retry/login action shortly afterwards.
        QTimer.singleShot(0, self, self._refresh_visible_probes)
        self._startup_timer.start()
        self._mcp_timer.start()

    def _refresh_visible_probes(self) -> None:
        if not self.isVisible():
            return
        self.local_models_refresh_requested.emit()
        self._probe_chatgpt_account()
        with perf_timer("settings.deferred: _refresh_startup_status (async)"):
            self._refresh_startup_status()
        self._refresh_mcp_status()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._watch_memory()
        self._watch_cron_settings()
        self._startup_timer.stop()
        self._mcp_timer.stop()

    # ── Style ─────────────────────────────────────────────────────────────

    def _apply_style(self) -> None:
        # Style is applied at the MainPopup level (one stylesheet for the
        # whole window); this method exists for symmetry / future-proofing.
        return


# ── OSIA identity panel (Bloc 6) ─────────────────────────────────────────────

class _OsiaPanel(QWidget):
    """OSIA identity page — edit the assistant's *personality* and manage its
    *skill* files.

    * Personality — a single Markdown document (``~/.osia/personality.md``)
      shown in a multi-line editor with Save / Reset-to-default. It is
      prepended to the system prompt at conversation start.
    * Skills — one Markdown file per skill (``~/.osia/skills/*.md``), each with
      an enable/disable toggle, an inline editor and a delete button. The "+"
      button creates a new skill from a template. Enabled skills are appended
      to the system prompt; the enabled set persists in ``settings.json``
      (``skills_enabled``).

    Persistence lives in :mod:`osia.personality`; this panel is just the editor
    chrome. Changes take effect at the start of the next conversation, when
    :func:`osia.agent.get_system_prompt` re-reads both from disk.
    """

    def __init__(self):
        super().__init__()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        header = QHBoxLayout()
        # "OSIA" is a proper noun — shown verbatim like the other panel titles.
        title = QLabel("OSIA")
        title.setObjectName("panelTitle")
        header.addWidget(title)
        header.addStretch()
        outer.addLayout(header)

        scroll = QScrollArea()
        scroll.setObjectName("panelScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        host = QWidget()
        host.setObjectName("panelHost")
        v = QVBoxLayout(host)
        # Keep the final control row fully reachable at the
        # compact 440x560 popup height after long wrapped plan details.
        v.setContentsMargins(0, 0, 6, 56)
        v.setSpacing(14)
        v.addWidget(self._build_personality_section())
        v.addWidget(self._build_skills_section())
        v.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        # Re-translate this panel's chrome when the UI language changes.
        i18n.add_listener(self._retranslate)
        self.destroyed.connect(lambda: i18n.remove_listener(self._retranslate))

        self._load_state()

    # ── Personality section ────────────────────────────────────────────────

    def _build_personality_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._pers_title = QLabel(i18n.t("osia.personality"))
        self._pers_title.setObjectName("sectionTitle")
        self._pers_sub = QLabel(i18n.t("osia.personality_sub"))
        self._pers_sub.setObjectName("sectionSub")
        self._pers_sub.setWordWrap(True)
        l.addWidget(self._pers_title)
        l.addWidget(self._pers_sub)

        self._pers_edit = QTextEdit()
        self._pers_edit.setObjectName("mdEditor")
        self._pers_edit.setAcceptRichText(False)
        self._pers_edit.setMinimumHeight(150)
        l.addWidget(self._pers_edit)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self._pers_save_btn = QPushButton(i18n.t("provider.save"))
        self._pers_save_btn.setObjectName("saveBtn")
        self._pers_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pers_save_btn.clicked.connect(self._on_personality_save)
        self._pers_reset_btn = QPushButton(i18n.t("osia.reset_default"))
        self._pers_reset_btn.setObjectName("ghostBtn")
        self._pers_reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pers_reset_btn.clicked.connect(self._on_personality_reset)
        btn_row.addWidget(self._pers_save_btn)
        btn_row.addWidget(self._pers_reset_btn)
        btn_row.addStretch()
        l.addLayout(btn_row)
        return wrap

    def _on_personality_save(self) -> None:
        personality.save_personality(self._pers_edit.toPlainText())
        self._flash_saved(self._pers_save_btn)

    def _on_personality_reset(self) -> None:
        text = personality.reset_personality()
        self._pers_edit.setPlainText(text)
        self._flash_saved(self._pers_save_btn)

    def _flash_saved(self, btn: QPushButton) -> None:
        """Flash a save button green for 1.5s (same pattern as _ProviderCard)."""
        btn.setText(i18n.t("provider.saved"))
        btn.setProperty("saved", True)
        btn.style().unpolish(btn)
        btn.style().polish(btn)

        def restore(b=btn):
            # The button may have been destroyed by a re-render in the meantime.
            if _is_deleted(b):
                return
            b.setProperty("saved", False)
            b.setText(i18n.t("provider.save"))
            b.style().unpolish(b)
            b.style().polish(b)

        QTimer.singleShot(1500, btn, restore)

    # ── Skills section ─────────────────────────────────────────────────────

    def _build_skills_section(self) -> QFrame:
        wrap = QFrame()
        wrap.setObjectName("section")
        l = QVBoxLayout(wrap)
        l.setContentsMargins(14, 12, 14, 12)
        l.setSpacing(8)

        self._skills_title = QLabel(i18n.t("osia.skills"))
        self._skills_title.setObjectName("sectionTitle")
        self._skills_sub = QLabel(i18n.t("osia.skills_sub"))
        self._skills_sub.setObjectName("sectionSub")
        self._skills_sub.setWordWrap(True)
        l.addWidget(self._skills_title)
        l.addWidget(self._skills_sub)

        host_wrap = QWidget()
        self._skills_host = QVBoxLayout(host_wrap)
        self._skills_host.setContentsMargins(0, 0, 0, 0)
        self._skills_host.setSpacing(8)
        l.addWidget(host_wrap)

        self._skills_add_btn = QPushButton("＋ " + i18n.t("osia.skill_add"))
        self._skills_add_btn.setObjectName("primaryBtn")
        self._skills_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._skills_add_btn.clicked.connect(self._on_skill_add)
        l.addWidget(self._skills_add_btn, 0, Qt.AlignmentFlag.AlignLeft)
        return wrap

    def _render_skills(self) -> None:
        host = self._skills_host
        while host.count():
            item = host.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        skills = personality.list_skills()
        if not skills:
            empty = QLabel(i18n.t("osia.skills_empty"))
            empty.setObjectName("providerSub")
            empty.setWordWrap(True)
            host.addWidget(empty)
            return
        for name in skills:
            host.addWidget(self._build_skill_row(name))

    def _build_skill_row(self, name: str) -> QWidget:
        row = QFrame()
        row.setObjectName("providerCard")
        v = QVBoxLayout(row)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(6)

        # Row A — filename, enable/disable toggle, edit, delete.
        top = QHBoxLayout()
        top.setSpacing(6)
        label = QLabel(name)
        label.setObjectName("providerName")
        enable = OsiaSwitch()
        enable.setChecked(personality.is_skill_enabled(name))
        enable.setToolTip(i18n.t("osia.skill_toggle"))
        enable.stateChanged.connect(
            lambda _s, n=name, c=enable:
                self._on_skill_toggle(n, c)
        )
        edit_btn = QPushButton("✎")
        edit_btn.setObjectName("ghostBtn")
        edit_btn.setFixedSize(28, 28)
        edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_btn.setToolTip(i18n.t("osia.skill_edit"))
        rm = QPushButton("✕")
        rm.setObjectName("convDel")
        rm.setFixedSize(28, 28)
        rm.setCursor(Qt.CursorShape.PointingHandCursor)
        rm.setToolTip(i18n.t("osia.skill_delete"))
        rm.clicked.connect(lambda _=False, n=name: self._on_skill_delete(n))
        top.addWidget(label, 1)
        top.addWidget(enable)
        top.addWidget(edit_btn)
        top.addWidget(rm)
        v.addLayout(top)

        # Row B — inline editor, hidden until the ✎ button is clicked.
        editor_wrap = QWidget()
        ev = QVBoxLayout(editor_wrap)
        ev.setContentsMargins(0, 4, 0, 0)
        ev.setSpacing(6)
        editor = QTextEdit()
        editor.setObjectName("mdEditor")
        editor.setAcceptRichText(False)
        editor.setMinimumHeight(140)
        editor.setPlainText(personality.read_skill(name))
        ev.addWidget(editor)
        ed_btns = QHBoxLayout()
        ed_btns.setSpacing(8)
        save_btn = QPushButton(i18n.t("provider.save"))
        save_btn.setObjectName("saveBtn")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(
            lambda _=False, n=name, e=editor, b=save_btn, c=enable:
                self._on_skill_save(n, e, b, c)
        )
        close_btn = QPushButton(i18n.t("osia.skill_close"))
        close_btn.setObjectName("ghostBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(
            lambda _=False, w=editor_wrap: w.setVisible(False)
        )
        ed_btns.addWidget(save_btn)
        ed_btns.addWidget(close_btn)
        ed_btns.addStretch()
        ev.addLayout(ed_btns)
        editor_wrap.setVisible(False)
        v.addWidget(editor_wrap)

        edit_btn.clicked.connect(
            lambda _=False, w=editor_wrap, e=editor, n=name:
                self._toggle_skill_editor(w, e, n)
        )
        return row

    @staticmethod
    def _on_skill_toggle(name: str, checkbox: OsiaSwitch) -> None:
        effective = personality.set_skill_enabled(name, checkbox.isChecked())
        if checkbox.isChecked() != effective:
            checkbox.blockSignals(True)
            checkbox.setChecked(effective)
            checkbox.blockSignals(False)

    def _toggle_skill_editor(self, wrap: QWidget, editor: QTextEdit,
                             name: str) -> None:
        if wrap.isVisible():
            wrap.setVisible(False)
        else:
            # Reload from disk so the editor reflects any external change.
            editor.setPlainText(personality.read_skill(name))
            wrap.setVisible(True)

    def _on_skill_save(self, name: str, editor: QTextEdit,
                       btn: QPushButton, checkbox: OsiaSwitch) -> None:
        personality.write_skill(name, editor.toPlainText())
        checkbox.blockSignals(True)
        checkbox.setChecked(personality.is_skill_enabled(name))
        checkbox.blockSignals(False)
        self._flash_saved(btn)

    def _on_skill_add(self) -> None:
        name, ok = QInputDialog.getText(
            self, i18n.t("osia.skill_new_title"), i18n.t("osia.skill_new_prompt")
        )
        if not ok:
            return
        if personality.create_skill(name):
            self._render_skills()

    def _on_skill_delete(self, name: str) -> None:
        personality.delete_skill(name)
        self._render_skills()

    # ── State ──────────────────────────────────────────────────────────────

    def _load_state(self) -> None:
        self._pers_edit.setPlainText(personality.load_personality())
        self._render_skills()

    def refresh(self) -> None:
        """Reload personality + skills from disk — called when the tab opens."""
        self._load_state()

    def _retranslate(self) -> None:
        self._pers_title.setText(i18n.t("osia.personality"))
        self._pers_sub.setText(i18n.t("osia.personality_sub"))
        if not self._pers_save_btn.property("saved"):
            self._pers_save_btn.setText(i18n.t("provider.save"))
        self._pers_reset_btn.setText(i18n.t("osia.reset_default"))
        self._skills_title.setText(i18n.t("osia.skills"))
        self._skills_sub.setText(i18n.t("osia.skills_sub"))
        self._skills_add_btn.setText("＋ " + i18n.t("osia.skill_add"))
        # Deliberately do NOT rebuild the skill rows here: _render_skills() is
        # destructive (it tears down every row, collapsing any open inline
        # editor and discarding unsaved edits). The language selector lives on
        # the Settings page, so these rows are never visible at the moment the
        # language changes, and they re-translate on the next refresh() (every
        # time the OSIA tab is opened).


# ── Bottom-nav button ────────────────────────────────────────────────────────

class _NavButton(QPushButton):
    """A bottom-nav button that paints a crisp vector icon.

    Qt's emoji rendering is inconsistent across platforms, so each nav entry
    draws its own glyph via ``QPainterPath``:

    * ``conv``       — a rounded speech bubble (Conversations)
    * ``models``     — a four-point sparkle/star (Models)
    * ``settings``   — a gear (Settings)
    * ``osia``       — a person/identity silhouette (OSIA personality + skills)

    The active tab gets a rounded violet pill behind the icon and the icon
    itself switches to the violet accent; hover shows a softer violet wash.
    """

    ICON_PX = 23

    def __init__(self, kind: str, tooltip: str):
        super().__init__()
        self._kind = kind
        # i18n key for the tooltip, set by the owner; None for proper nouns
        # (e.g. "OSIA") that are shown verbatim and never translated.
        self._tip_key: str | None = None
        self.setObjectName("navBtn")
        self.setCheckable(True)
        self.setFixedSize(46, 50)
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hover_target = 0.0
        self._hover_progress = 0.0
        self._selection_progress = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._update_highlight)
        self.toggled.connect(lambda: self._animate_highlight(MOTION.page_ms))

    def enterEvent(self, event):
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def _animate_hover(self, target: float) -> None:
        self._hover_target = target
        self._animate_highlight(MOTION.micro_ms)

    def _animate_highlight(self, duration_ms: int) -> None:
        target = QPointF(self._hover_target, float(self.isChecked()))
        start = QPointF(self._hover_progress, self._selection_progress)
        self._hover_anim.stop()
        if reduced_motion_requested(self) or not self.isVisible():
            self._update_highlight(target)
            return
        self._hover_anim.setDuration(duration_ms)
        self._hover_anim.setCurrentTime(0)
        self._hover_anim.setStartValue(start)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def _update_highlight(self, value: QPointF) -> None:
        self._hover_progress = value.x()
        self._selection_progress = value.y()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = get_theme_manager().palette

        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        active = self.isChecked()

        highlight = (
            55 if self.isDown()
            else round(max(35 * self._selection_progress, 24 * self._hover_progress,
                           45 if self.hasFocus() else 0))
        )
        if highlight:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(palette.color("primary", highlight))
            p.drawRoundedRect(rect, 12, 12)

        if self._selection_progress > 0:
            marker_width = 18 * self._selection_progress
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(
                palette.color("primary", round(255 * self._selection_progress))
            )
            p.drawRoundedRect(
                QRectF((self.width() - marker_width) / 2, self.height() - 8,
                       marker_width, 2.5),
                1.25, 1.25,
            )

        # Active icons use the accent and the other icons use the foreground.
        color = (palette.color("primary") if active
                 else palette.color("text", 200))

        cx = self.width() / 2
        cy = self.height() / 2 - 2
        s = self.ICON_PX
        paint_nav_icon(p, self._kind, cx, cy, s, color)
        p.end()


# ── Central page stack ────────────────────────────────────────────────────────

class _CentralStack(QStackedWidget):
    """The QStackedWidget that hosts MainPopup's pages, with ONE behavioural
    tweak that completes the Settings-reopen hit-test fix (see the
    ``SetNoConstraint`` / Ignored-vertical notes in ``MainPopup.__init__``).

    Root cause (proven by headless sizeHint instrumentation): the Settings page
    carries a word-wrapped title ``QLabel#panelTitle`` — the only panel title
    that wraps — so that page, and therefore THIS stack, reports
    ``hasHeightForWidth() == True``. When a top-level ``QVBoxLayout`` sizes a
    child that has height-for-width it sizes it via ``heightForWidth()`` instead
    of ``sizeHint()``, and that path is IMMUNE to the ``QSizePolicy.Ignored``
    vertical zeroing applied to this stack. So with Settings active the stack's
    tall max-page content height (≈337 with these fonts, ≈440 with Windows
    fonts) leaks straight into ``MainPopup.sizeHint()`` (≈620 on Windows). On
    the frameless + translucent Win32 window the native HWND then maps to that
    oversized hint PAST ``setFixedHeight(POPUP_H)`` — the ~60px dead native
    strip that mis-routes clicks/hover on reopen. Other one-line-title pages
    tie that height via their own ``QScrollArea`` but do NOT trigger the bug
    because their titles do not wrap, so they have no height-for-width and the
    Ignored vertical policy already nulls them.

    Reporting ``hasHeightForWidth() == False`` here forces the top-level layout
    back onto the (zeroable) ``sizeHint`` path, so the Ignored vertical policy
    set in ``__init__`` can null this stack's height contribution for EVERY
    page, Settings included → ``MainPopup.sizeHint()`` collapses to its chrome
    height (well under ``POPUP_H``) and the explicit ``setFixedHeight(POPUP_H)``
    minimum becomes the sole authority, so the native HWND maps to POPUP_H.

    Nothing else changes: the stack is given its height by its stretch factor in
    the outer layout (``addWidget(self._stack, 1)``) and distributes it to the
    current page exactly as before, so every page — and the Settings
    ``QScrollArea`` — is sized and scrolls unchanged. Each page's OWN internal
    layout still honours height-for-width for its word-wrapped labels (this
    override only affects how the TOP-LEVEL layout measures the stack).
    """

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt method name)
        return False


# ── MainPopup ───────────────────────────────────────────────────────────────

class MainPopup(QWidget):
    """Floating glass panel anchored just below the Dynamic Island."""

    send_text = Signal(str)
    submit_draft = Signal(str, object)
    submit_directive_draft = Signal(str, object, object)
    informational_requested = Signal(str)
    control_requested = Signal()
    context_compaction_requested = Signal()
    pick_file = Signal(str, str)
    new_conversation = Signal()
    open_conversation = Signal(str)
    rename_conversation = Signal(str, str)
    delete_conversation = Signal(str)
    folder_mutation_requested = Signal(dict)
    bulk_delete_ungrouped_requested = Signal(int, object)
    model_changed = Signal(str, str)
    api_keys_saved = Signal(dict)
    chatgpt_status_changed = Signal(dict)
    # Re-emitted from the settings panel: the floating-capsule visibility toggle
    # (WOR-22). The host wires it to the Dynamic Island's set_capsule_visible.
    capsule_visibility_changed = Signal(bool)
    # Compatibility signal retained for older hosts; the disabled settings row
    # can only emit False in this release.
    wake_word_enabled_changed = Signal(bool)
    chat_execution_cancel_requested = Signal(dict)
    _local_models_ready = Signal(list)
    _remote_catalogue_ready = Signal(list)

    # Index of the chat page in the QStackedWidget.
    PAGE_CHAT = 0
    PAGE_CONVS = 1
    PAGE_MODELS = 2
    PAGE_SETTINGS = 3
    PAGE_OSIA = 4

    def __init__(self):
        super().__init__()

        self._update_controller = UpdateController(self)

        self._theme = get_theme_manager()
        self._motion = MotionController(
            self,
            reduced_motion=lambda: reduced_motion_requested(self),
        )
        self._window_opacity_anim = QPropertyAnimation(
            self, b"windowOpacity", self
        )
        self._window_opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._window_opacity_anim.finished.connect(
            self._on_window_opacity_finished
        )
        self._hiding = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # WOR-48 P3 — the width is dynamic per page (COMPACT ↔ WIDE, see
        # _animate_width), so the window is no longer setFixedSize: the height
        # stays locked at POPUP_H while the width is only bounded so the
        # geometry animation can tween it. The window has no native resize
        # edges (frameless Tool window), so only _animate_width changes it.
        self.setFixedHeight(POPUP_H)
        self.setMinimumWidth(POPUP_W)
        self.setMaximumWidth(POPUP_W_WIDE)
        self.resize(POPUP_W, POPUP_H)

        # WOR-48 audit #2 — the 440<->640 width change now SNAPS instantly (see
        # _animate_width). The old geometry tween slid the settings category nav
        # under the cursor mid-flight, so the first category click frequently
        # missed (~50% settings "freeze"). The QPropertyAnimation object is kept
        # only so _finish_width_anim() stays a harmless no-op; it is never started.
        self._width_anim = QPropertyAnimation(self, b"geometry", self)
        self._width_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        # The Dynamic Island capsule the popup anchors to (set_anchor) —
        # when set, the popup opens just below the capsule's CURRENT
        # position instead of a fixed screen coordinate.
        self._anchor: QWidget | None = None
        # WOR-74: window dragging is delegated to the OS via startSystemMove()
        # (see mousePressEvent) — there is no Python-side drag state to hold.

        # Soft shadow — WOR-48 audit #2: NO QGraphicsDropShadowEffect. An
        # installed graphics effect makes Qt render the widget into an off-screen
        # buffer, which defeats the per-frame transparent clear in paintEvent and
        # leaves ghost rectangles when this translucent window is dragged/resized.
        # The non-Windows drop shadow is instead painted by hand in paintEvent,
        # inside the SHADOW_MARGIN canvas band → it lives in the backing store
        # and is wiped clean every frame (no ghosts). WOR-237 skips only those
        # rings on Windows. No setGraphicsEffect anywhere.

        outer = QVBoxLayout(self)
        # Settings-reopen hit-test fix (root cause). MainPopup is a top-level
        # window, so this top-level layout defaults to SetDefaultConstraint —
        # whose activate() does `window.setMinimumSize(layout.totalMinimumSize())`
        # on every layout pass. totalMinimumSize() is dominated by the central
        # QStackedWidget's minimumSize (= MAX over ALL pages = the Settings
        # master-detail page, ~800x700). Once Settings has been laid out once its
        # heavy minimumSize is cached, so on the NEXT reopen the layout forces the
        # window minimum to ~800x700 — overriding setFixedHeight(POPUP_H) (min-h
        # 700 > max-h 560 ⇒ the native window grows to ~775) and setMaximumWidth
        # (POPUP_W_WIDE). That oversized native top-level (~800x775 around 640x560
        # of painted content) is what mis-routes mouse events: clicks/hover land
        # in the dead oversized region and never reach the inner widgets. It also
        # re-fires AFTER anchor_below_island()'s setGeometry on the post-show
        # LayoutRequest, so pinning geometry / WA_Resized there cannot hold it.
        # SetNoConstraint makes activate() a no-op for the window's min/max, so
        # the explicit setFixedHeight/min/max-width below are the SOLE size
        # authority and the per-page setGeometry (440 or 640 × 560) always wins.
        # Settings content that exceeds the height scrolls inside its own
        # QScrollArea exactly as before — the window never grows to fit it.
        outer.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        # WOR-48 audit #2: outer margin = SHADOW_MARGIN (transparent canvas band
        # for the hand-painted drop shadow that replaced QGraphicsDropShadowEffect)
        # + the card's own 11px internal padding, preserved from before. Total
        # ~38px; the card itself is inset by SHADOW_MARGIN in paintEvent.
        _m = SHADOW_MARGIN + 11
        outer.setContentsMargins(_m, _m, _m, _m)
        outer.setSpacing(6)

        close_btn = QPushButton("✕")
        close_btn.setObjectName("closeBtn")
        close_btn.setFixedSize(30, 30)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self._hide_animated)

        outer.addWidget(close_btn, 0, Qt.AlignmentFlag.AlignRight)

        self._update_banner = UpdateBanner(self)
        outer.addWidget(self._update_banner)

        # Central stack
        # Settings-reopen hit-test fix (APPROACH A — the Qt-recommended lever).
        # Two cooperating measures stop the central stack's tall max-page content
        # height from inflating MainPopup.sizeHint() (and thus the native HWND on
        # the frameless+translucent Win32 window) past setFixedHeight(POPUP_H):
        #   1. _CentralStack.hasHeightForWidth() -> False (see that class) keeps
        #      the Settings page's word-wrapped-title height-for-width OFF the
        #      top-level layout's height-for-width path.
        #   2. The Ignored VERTICAL size policy below makes this stack's height
        #      sizeHint a no-op for the top-level layout's totalSizeHint.
        # The stack still FILLS the window via its stretch factor (addWidget
        # below) and clips/scrolls each page's content exactly as before — only
        # the sizeHint propagation to the top level changes. This pairs with the
        # outer-layout SetNoConstraint above (which caps the window MINIMUM); the
        # two together leave setFixedHeight(POPUP_H) / min/max-width as the sole
        # size authority, so the native HWND maps to POPUP_W(_WIDE) x POPUP_H.
        self._stack = _CentralStack()
        _stack_sp = self._stack.sizePolicy()
        _stack_sp.setVerticalPolicy(QSizePolicy.Policy.Ignored)
        self._stack.setSizePolicy(_stack_sp)
        self._chat = _ChatPage()
        self._chat.send_text.connect(self.send_text.emit)
        self._chat.submit_draft.connect(self.submit_draft.emit)
        self._chat.submit_directive_draft.connect(
            self.submit_directive_draft.emit
        )
        self._chat.informational_requested.connect(
            self.informational_requested.emit
        )
        self._chat.control_requested.connect(self.control_requested.emit)
        self._chat.context_compaction_requested.connect(self.context_compaction_requested.emit)
        self._chat.execution_cancel_requested.connect(
            self._on_chat_execution_cancel_requested
        )
        self._chat.pick_file.connect(self.pick_file.emit)

        self._convs = _ConversationsPanel()
        self._convs.new_conversation.connect(self._on_new_conv)
        self._convs.open_conversation.connect(self._on_open_conv)
        self._convs.rename_conversation.connect(self.rename_conversation.emit)
        self._convs.delete_conversation.connect(self.delete_conversation.emit)
        self._convs.folder_mutation_requested.connect(
            self.folder_mutation_requested.emit
        )
        self._convs.bulk_delete_ungrouped_requested.connect(
            self.bulk_delete_ungrouped_requested.emit
        )

        self._model_remote_models: list[dict] = []
        self._model_account_status: dict = {}
        self._model_inventory: list[dict] = []

        self._models = _ModelPanel()
        self._models.model_changed.connect(self._on_model_selected)

        self._settings = _SettingsPanel(self._update_controller)
        self._settings.api_keys_saved.connect(self._on_api_keys_saved)
        self._settings.chatgpt_status_changed.connect(
            self._on_chatgpt_status_changed
        )
        self._models.account_refresh_requested.connect(
            self._settings._probe_chatgpt_account
        )
        self._models.local_models_refresh_requested.connect(
            self._request_local_models_refresh
        )
        self._models.remote_models_refresh_requested.connect(self._refresh_remote_if_due)
        self._models.local_rescan_requested.connect(self._rescan_local_models)
        self._settings.local_models_refresh_requested.connect(
            self._request_local_models_refresh
        )
        self._chat._slash_palette.inventory_requested.connect(self._settings._probe_chatgpt_account)
        self._chat._slash_palette.inventory_requested.connect(self._request_local_models_refresh)
        self._chat._slash_palette.inventory_requested.connect(self._refresh_remote_if_due)
        self._local_models_ready.connect(self._apply_local_models)
        self._remote_catalogue_ready.connect(self.set_remote_models)
        self._remote_catalogue_timer = QTimer(self)
        self._remote_catalogue_timer.setInterval(10 * 60 * 1000)
        self._remote_catalogue_timer.timeout.connect(self._refresh_remote_if_due)
        self._remote_catalogue_timer.start()
        self._settings.capsule_visibility_changed.connect(
            self.capsule_visibility_changed.emit
        )
        self._settings.wake_word_enabled_changed.connect(
            self.wake_word_enabled_changed.emit
        )
        self._settings.getting_started_requested.connect(
            lambda: self.show_onboarding(automatic=False)
        )
        self._update_controller.state_changed.connect(self._update_banner.apply_state)
        self._update_banner.view_requested.connect(self._show_update_details)
        self._update_banner.install_requested.connect(
            lambda: self._update_controller.install(self)
        )
        self._update_banner.dismiss_requested.connect(self._update_controller.dismiss)
        self._update_banner.apply_state(self._update_controller.state)

        self._osia = _OsiaPanel()

        self._refresh_model_inventory()

        self._stack.addWidget(self._chat)
        self._stack.addWidget(self._convs)
        self._stack.addWidget(self._models)
        self._stack.addWidget(self._settings)
        self._stack.addWidget(self._osia)
        outer.addWidget(self._stack, 1)
        self._active_conversation_id: str | None = None
        self._busy_conversation_ids: set[str] = set()
        self._tool_status_by_turn: dict[tuple[str, str, str, str], str] = {}
        self._thinking_by_key: dict[tuple[str, str, str, str], dict] = {}
        self._thinking_safe_by_key: dict[
            tuple[str, str, str, str], dict[str, object]
        ] = {}
        self._active_thinking_key_by_conversation: dict[
            str, tuple[str, str, str, str]
        ] = {}
        self._turn_binding_by_key: dict[
            tuple[str, str, str, str], dict[str, str]
        ] = {}
        self._cancelled_thinking_keys: set[
            tuple[str, str, str, str]
        ] = set()
        self._stop_notice_keys: set[tuple[str, str, str, str]] = set()
        self._retired_thinking_keys: set[
            tuple[str, str, str, str]
        ] = set()
        self._terminal_thinking_keys: set[
            tuple[str, str, str, str]
        ] = set()
        self._onboarding_dialog = None

        # Bottom nav
        nav = QHBoxLayout()
        nav.setContentsMargins(4, 3, 4, 3)
        nav.setSpacing(20)
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)

        self._nav_buttons: dict[int, QPushButton] = {}
        # "OSIA" is a proper noun (tip_key=None) — shown verbatim; the others
        # carry an i18n key so their tooltips re-translate on language change.
        for page_idx, kind, tip_key in [
            (self.PAGE_CONVS,      "conv",       "nav.conversations"),
            (self.PAGE_MODELS,     "models",     "nav.models"),
            (self.PAGE_SETTINGS,   "settings",   "nav.settings"),
            (self.PAGE_OSIA,       "osia",       None),
        ]:
            tooltip = i18n.t(tip_key) if tip_key else "OSIA"
            btn = _NavButton(kind, tooltip)
            btn._tip_key = tip_key
            btn.clicked.connect(
                lambda _checked=False, idx=page_idx: self._on_nav_clicked(idx)
            )
            self._nav_group.addButton(btn, page_idx)
            self._nav_buttons[page_idx] = btn

        # Keep nav tooltips translated on language change.
        i18n.add_listener(self._retranslate_nav)
        self.destroyed.connect(
            lambda: i18n.remove_listener(self._retranslate_nav)
        )

        nav.addStretch()
        for btn in self._nav_buttons.values():
            nav.addWidget(btn)
        nav.addStretch()
        outer.addLayout(nav)

        self._theme_transition = ThemeTransition(self)
        self._page_transition = ContentTransition(self._stack)
        self._theme.theme_changing.connect(self._theme_transition.capture)
        self._theme.theme_changed.connect(self._on_theme_changed)
        self._theme.theme_changed.connect(self._theme_transition.start)
        self._apply_style()
        self._button_cursor_policy = ButtonCursorPolicy(self)
        self._stack.setCurrentIndex(self.PAGE_CHAT)
        QTimer.singleShot(0, self, self._request_local_models_refresh)

    # ── Window placement ──────────────────────────────────────────────────

    def _show_update_details(self) -> None:
        self.show_settings_category("settings.cat.updates")

    def show_settings_category(
        self, category_key: str, *, select_chatgpt: bool = False,
    ) -> None:
        """Open one Settings category without the active-nav toggle behavior."""

        self._switch_page(self.PAGE_SETTINGS)
        button = self._nav_buttons.get(self.PAGE_SETTINGS)
        if button is not None:
            button.setChecked(True)
        self._animate_width(POPUP_W_WIDE)
        if category_key == "settings.cat.models":
            self._settings.show_answer_settings(chatgpt=select_chatgpt)
        elif category_key == "settings.cat.mobile":
            self._settings.show_mobile_settings()
        else:
            self._settings.show_category(category_key)
        if not self.isVisible():
            self._show_animated()

    def show_onboarding(self, *, automatic: bool = False, state_path=None) -> None:
        """Show the native guide; manual reopening never resets configuration."""

        if not _is_deleted(self._onboarding_dialog):
            try:
                if self._onboarding_dialog.isVisible():
                    self._onboarding_dialog.raise_()
                    self._onboarding_dialog.activateWindow()
                    return
            except RuntimeError:
                pass
        from osia.gui.onboarding import OnboardingDialog

        dialog = OnboardingDialog(
            self, automatic=automatic, state_path=state_path,
        )
        dialog.finished.connect(dialog.deleteLater)
        self._onboarding_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def set_anchor(self, widget: QWidget) -> None:
        """Set the widget (the Dynamic Island capsule) the popup opens under.

        The capsule is draggable, so its geometry is re-read on every
        :meth:`toggle` — the popup always opens below wherever the capsule
        currently is.
        """
        self._anchor = widget

    def anchor_below_island(self, island_geom_bottom_y: int = 60) -> None:
        # A still-running width tween would keep writing stale geometry over
        # the position computed here — settle it first.
        self._finish_width_anim()
        screen = self.screen() or QApplication.primaryScreen()
        geo = screen.availableGeometry()

        # Place the window at the ACTIVE PAGE's width + the fixed height and set
        # its geometry explicitly (not just move()), so reopen maps in-bounds.
        # The DEFINITIVE cure for the Settings-reopen oversize (native window
        # ~800x775 swallowing mouse events around the 640x560 content) is the
        # SetNoConstraint on the outer layout in __init__ — that stops the
        # top-level layout from forcing the window minimum up to the Settings
        # page's cached ~800x700 minimumSize. This setGeometry just supplies the
        # correct in-bounds per-page geometry: WIDE for the Settings master-detail
        # page, COMPACT for every other page; target_h is always the fixed
        # POPUP_H. First-open is unaffected — it opens on PAGE_CHAT (COMPACT) and
        # still snaps 440→640 in-place via _animate_width when the Settings nav is
        # clicked on the mapped window.
        target_w = (POPUP_W_WIDE
                    if self._stack.currentIndex() == self.PAGE_SETTINGS
                    else POPUP_W)
        target_h = POPUP_H

        if self._anchor is not None:
            # Follow the capsule's current position: horizontally centred
            # under it, just below it — on the capsule's screen. When there
            # isn't enough room below (capsule dragged near the bottom), the
            # popup flips above the capsule instead of covering it; the final
            # clamp keeps it fully visible in every case.
            island_geo = self._anchor.frameGeometry()
            island_screen = self._anchor.screen()
            if island_screen is not None:
                geo = island_screen.availableGeometry()
            x = island_geo.center().x() - target_w // 2
            y = island_geo.bottom() + 10
            if (y + target_h > geo.y() + geo.height()
                    and island_geo.top() - 10 - target_h >= geo.y()):
                y = island_geo.top() - 10 - target_h
            x = max(geo.x(), min(x, geo.x() + geo.width() - target_w))
            y = max(geo.y(), min(y, geo.y() + geo.height() - target_h))
            self.setGeometry(x, y, target_w, target_h)
            return

        # No anchor — legacy fixed placement at the top-centre of the screen.
        x = geo.x() + (geo.width() - target_w) // 2
        y = geo.y() + max(island_geom_bottom_y, 60)
        self.setGeometry(x, y, target_w, target_h)

    def _animate_width(self, target_w: int) -> None:
        """Resize the window to ``target_w`` (COMPACT or WIDE), instantly.

        WOR-48 audit #2: this used to TWEEN the geometry over several frames, but
        while the 440↔640 tween was mid-flight the settings category nav slid
        under the cursor, so the first category click frequently missed (the
        ~50% settings "freeze"). The width now SNAPS to its final value in a
        single setGeometry, so the window is never a moving target and the first
        click always lands. It still grows/shrinks symmetrically around its
        horizontal centre (so it stays put under the capsule) and is clamped
        on-screen exactly as before — only the animated interpolation is gone.
        """
        if self.width() == target_w:
            return
        self._width_anim.stop()
        cur = self.geometry()
        x = cur.x() + (cur.width() - target_w) // 2
        y = cur.y()
        screen = self.screen() or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        x = max(geo.x(), min(x, geo.x() + geo.width() - target_w))
        y = max(geo.y(), min(y, geo.y() + geo.height() - cur.height()))
        self.setGeometry(QRect(x, y, target_w, cur.height()))
        self.update()  # repaint the resized translucent canvas cleanly

    def _finish_width_anim(self) -> None:
        """If the width tween is mid-flight, jump it straight to its end state.

        Called before anything that repositions the window wholesale
        (re-anchoring on toggle, dragging) so a running animation never fights
        the explicit move — or keeps interpolating toward stale coordinates
        after it.
        """
        if self._width_anim.state() == QPropertyAnimation.State.Running:
            end = self._width_anim.endValue()
            self._width_anim.stop()
            if isinstance(end, QRect):
                self.setGeometry(end)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._request_local_models_refresh()
        self._sync_model_selection()
        if sys.platform == "win32" and QApplication.platformName() == "windows":
            # Qt can set the DWM corner preference while showing the HWND.
            QTimer.singleShot(0, self, lambda: use_painted_window_corners(self))

    def toggle(self) -> None:
        if self.isVisible() and not self._hiding:
            self._hide_animated()
        else:
            self._show_animated()

    def _show_animated(self) -> None:
        self._window_opacity_anim.stop()
        self._hiding = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.anchor_below_island()
        if reduced_motion_requested(self):
            self.setWindowOpacity(1.0)
            self.show()
        else:
            self.setWindowOpacity(0.0)
            self.show()
            self._window_opacity_anim.setDuration(MOTION.appearance_ms)
            self._window_opacity_anim.setStartValue(0.0)
            self._window_opacity_anim.setEndValue(1.0)
            self._window_opacity_anim.start()
        self.raise_()
        self.activateWindow()

    def _hide_animated(self) -> None:
        if not self.isVisible():
            return
        self._window_opacity_anim.stop()
        if reduced_motion_requested(self):
            self._hiding = False
            self.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, False
            )
            self.hide()
            self.setWindowOpacity(1.0)
            return
        self._hiding = True
        # The fading surface stops intercepting desktop clicks immediately.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._window_opacity_anim.setDuration(MOTION.micro_ms)
        self._window_opacity_anim.setStartValue(self.windowOpacity())
        self._window_opacity_anim.setEndValue(0.0)
        self._window_opacity_anim.start()

    def _on_window_opacity_finished(self) -> None:
        if not self._hiding:
            return
        self._hiding = False
        self.hide()
        self.setWindowOpacity(1.0)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)

    # ── Public API ────────────────────────────────────────────────────────

    def show_chat(self) -> None:
        self._switch_page(self.PAGE_CHAT)
        for b in self._nav_buttons.values():
            b.setChecked(False)
        self._apply_current_busy()
        # Leaving settings via any "back to chat" path shrinks back to COMPACT.
        self._animate_width(POPUP_W)

    def set_messages(self, messages: list[dict]) -> None:
        self._chat.set_messages(messages)
        self._apply_current_activity()

    def bind_unbound_draft(self, conversation_id: str) -> None:
        self._chat.bind_unbound_draft(conversation_id)

    def accept_draft_submission(self, attachment_ids) -> bool:
        return self._chat.accept_draft_submission(attachment_ids)

    def accept_directive_submission(self, attachment_ids=()) -> bool:
        return self._chat.accept_directive_submission(attachment_ids)

    def show_slash_information(self, payload: dict) -> None:
        title = str(payload.get("title") or "OSIA")
        french = i18n.get_language() == "fr"
        if "commands" in payload:
            lines = []
            for item in payload["commands"]:
                hint = item.get("argument_hint")
                usage = f"{item['alias']} {hint}" if hint else item["alias"]
                lines.append(f"{usage}  ·  {item['description']}")
            message = QMessageBox(self)
            message.setWindowTitle(title)
            message.setTextFormat(Qt.TextFormat.PlainText)
            message.setText("\n\n".join(lines))
            message.exec()
            return

        from osia.gui.chat_status_view import status_lines

        dialog = QDialog(self)
        dialog.setObjectName("slashStatusDialog")
        dialog.setWindowTitle("État de la discussion" if french else "Chat status")
        dialog.resize(388, 320)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 16)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, 0, 4, 0)
        rows.setSpacing(12)
        for line in status_lines(payload, "fr" if french else "en"):
            label = QLabel(line)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            rows.addWidget(label)
        rows.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        close = QPushButton("Fermer" if french else "Close", objectName="slashStatusClose")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        dialog.exec()

    def show_attachment_error(self, error: DesktopAttachmentError) -> None:
        self._chat.show_attachment_error(error)

    def discard_conversation_draft(self, conversation_id: str | None) -> None:
        self._chat.discard_draft(conversation_id)

    def reset_conversation(self) -> None:
        """Clear the chat view back to its empty state and show the chat page.

        Display-only counterpart to the "Nouveau chat" action: used when the
        backend (agent history + active conversation) has already been reset
        elsewhere — e.g. the "nouveau chat" voice command (WOR-10).
        """
        self._chat.set_messages([])
        self.show_chat()

    def append_message(self, role: str, text: str) -> None:
        self._chat.append_message(role, text)

    def begin_chat_turn(self, binding: dict) -> bool:
        key = _ChatPage._binding_key(binding)
        if (
            key is None
            or key in self._terminal_thinking_keys
            or key in self._cancelled_thinking_keys
            or key in self._retired_thinking_keys
        ):
            return False
        conv_id = key[0]
        previous = self._active_thinking_key_by_conversation.get(conv_id)
        if previous is not None and previous != key:
            # A different key can only become active after the previous turn's
            # correlated terminal/busy-clear transition. Never let a stale
            # signal evict a live Thinking block.
            return False
        provider_id = _ChatThinkingTrace._safe_label(
            (binding or {}).get("provider_id"), maximum=64,
        )
        model_id = _ChatThinkingTrace._safe_label(
            (binding or {}).get("model_id"), maximum=160,
        )
        effective_reasoning = _ChatThinkingTrace._safe_label(
            (binding or {}).get("effective_reasoning"), maximum=64,
        )
        existing_binding = dict(self._turn_binding_by_key.get(key) or {})
        supplied_binding = {
            "conversation_id": key[0],
            "request_id": key[1],
            "turn_id": key[2],
            "run_id": key[3],
            "provider_id": provider_id,
            "model_id": model_id,
            "effective_reasoning": effective_reasoning,
        }
        if not all((provider_id, model_id, effective_reasoning)):
            return False
        if existing_binding and any(
            existing_binding.get(name) != value
            for name, value in supplied_binding.items()
        ):
            return False
        self._turn_binding_by_key[key] = dict(supplied_binding)
        self._active_thinking_key_by_conversation[conv_id] = key
        if conv_id == self._active_conversation_id:
            return self._chat.begin_turn(binding)
        return True

    def _stream_binding_is_current(self, binding: dict | None) -> bool:
        key = _ChatPage._binding_key(binding)
        expected = self._turn_binding_by_key.get(key) if key is not None else None
        supplied = {
            "conversation_id": key[0] if key is not None else "",
            "request_id": key[1] if key is not None else "",
            "turn_id": key[2] if key is not None else "",
            "run_id": key[3] if key is not None else "",
            "provider_id": _ChatThinkingTrace._safe_label(
                (binding or {}).get("provider_id"), maximum=64,
            ),
            "model_id": _ChatThinkingTrace._safe_label(
                (binding or {}).get("model_id"), maximum=160,
            ),
            "effective_reasoning": _ChatThinkingTrace._safe_label(
                (binding or {}).get("effective_reasoning"), maximum=64,
            ),
        }
        return bool(
            key is not None
            and isinstance(expected, dict)
            and supplied == expected
            and key[0] == self._active_conversation_id
            and self._active_thinking_key_by_conversation.get(key[0]) == key
        )

    def append_assistant_stream_chunk(
        self, text: str, binding: dict | None = None,
    ) -> bool:
        if not self._stream_binding_is_current(binding):
            return False
        return self._chat.append_assistant_stream_chunk(text, binding)

    def finalize_assistant_stream(
        self, text: str, binding: dict | None = None,
    ) -> bool:
        if not self._stream_binding_is_current(binding):
            return False
        return self._chat.finalize_assistant_stream(text, binding)

    def fail_assistant_stream(
        self, text: str, binding: dict | None = None,
    ) -> bool:
        if not self._stream_binding_is_current(binding):
            return False
        return self._chat.fail_assistant_stream(text, binding)

    def cancel_assistant_stream(self, *, flush: bool = True) -> None:
        self._chat.cancel_assistant_stream(flush=flush)

    def refresh_conversations(self, active_id: str | None) -> None:
        if active_id != self._active_conversation_id:
            self._chat.set_draft_context(active_id)
        self._active_conversation_id = active_id
        self._convs.set_active(active_id)
        self._apply_current_busy()

    def reload_conversations(self) -> None:
        self._convs.refresh()

    def preview_folder_toggle(self, folder_id, collapsed, operation_id) -> None:
        self._convs.preview_folder_toggle(folder_id, collapsed, operation_id)

    @Slot(str, str, object)
    def finish_folder_toggle(self, folder_id, operation_id, snapshot) -> None:
        self._convs.finish_folder_toggle(folder_id, operation_id, snapshot)

    def set_conversation_busy(self, conv_id: str, busy: bool) -> None:
        if not conv_id:
            return
        if busy:
            self._busy_conversation_ids.add(conv_id)
        else:
            self._busy_conversation_ids.discard(conv_id)
            for key in tuple(self._tool_status_by_turn):
                if key[0] == conv_id:
                    self._tool_status_by_turn.pop(key, None)
            active_key = self._active_thinking_key_by_conversation.pop(
                conv_id, None,
            )
            if conv_id == self._active_conversation_id and active_key is not None:
                self._retired_thinking_keys.add(active_key)
                trace = self._chat._thinking_widgets.get(active_key)
                if trace is not None:
                    trace.mark_inactive()
        self._apply_current_busy()

    def set_conversation_tool_status(self, conv_id: str, status: str) -> None:
        """Compatibility adapter for callers without a current turn key."""
        if not conv_id:
            return
        key = self._active_thinking_key_by_conversation.get(conv_id)
        if key is None:
            return
        self._tool_status_by_turn[key] = str(status or "")
        self._busy_conversation_ids.add(conv_id)
        self._apply_current_busy()

    def set_conversation_tool_status_for_turn(
        self, binding: dict, status: str,
    ) -> bool:
        key = _ChatPage._binding_key(binding)
        if key is None:
            return False
        conv_id = key[0]
        expected = self._turn_binding_by_key.get(key)
        supplied = {
            "conversation_id": key[0],
            "request_id": key[1],
            "turn_id": key[2],
            "run_id": key[3],
            "provider_id": _ChatThinkingTrace._safe_label(
                (binding or {}).get("provider_id"), maximum=64,
            ),
            "model_id": _ChatThinkingTrace._safe_label(
                (binding or {}).get("model_id"), maximum=160,
            ),
            "effective_reasoning": _ChatThinkingTrace._safe_label(
                (binding or {}).get("effective_reasoning"), maximum=64,
            ),
        }
        if (
            self._active_thinking_key_by_conversation.get(conv_id) != key
            or not isinstance(expected, dict)
            or supplied != expected
        ):
            return False
        self._tool_status_by_turn[key] = str(status or "")
        self._busy_conversation_ids.add(conv_id)
        self._apply_current_busy()
        return True

    def update_chat_execution_activity(self, payload: dict) -> bool:
        safe = _ChatThinkingTrace._safe_payload(payload)
        if not safe:
            return False
        key = tuple(
            str(safe[name])
            for name in ("conversation_id", "request_id", "turn_id", "run_id")
        )
        conv_id = key[0]
        active_key = self._active_thinking_key_by_conversation.get(conv_id)
        if active_key != key:
            return False
        expected = self._turn_binding_by_key.get(key)
        if not isinstance(expected, dict) or any(
            str(safe.get(name) or "") != str(expected.get(name) or "")
            for name in (
                "conversation_id", "request_id", "turn_id", "run_id",
                "provider_id", "model_id", "effective_reasoning",
            )
        ):
            return False
        if key in self._terminal_thinking_keys and not bool(safe.get("terminal")):
            return False
        previous = self._thinking_safe_by_key.get(key)
        if previous is not None:
            if bool(previous.get("terminal")):
                return bool(safe.get("terminal"))
            if int(safe.get("max_sequence") or 0) < int(
                previous.get("max_sequence") or 0
            ):
                return False
            previous_revisions = previous.get("event_revisions") or {}
            if any(
                int(revision) < int(previous_revisions.get(event_id) or 0)
                for event_id, revision in (
                    safe.get("event_revisions") or {}
                ).items()
            ):
                return False
        if bool(safe.get("cancel_requested")):
            self._cancelled_thinking_keys.add(key)
            self._chat.tombstone_cancelled_turn(safe)
        projected = _ChatThinkingTrace.merge_payload(
            self._thinking_by_key.get(key) or {}, dict(payload),
        )
        safe = _ChatThinkingTrace._safe_payload(projected)
        if key in self._cancelled_thinking_keys:
            projected["cancel_requested"] = True
            safe["cancel_requested"] = True
        if conv_id == self._active_conversation_id and active_key == key:
            if not self._chat.set_thinking_trace(projected):
                return False
        self._thinking_by_key[key] = projected
        self._thinking_safe_by_key[key] = safe
        if bool(safe.get("terminal")):
            self._terminal_thinking_keys.add(key)
        return True

    def _on_chat_execution_cancel_requested(self, payload: dict) -> None:
        key = _ChatPage._binding_key(payload)
        if key is None or key[0] != self._active_conversation_id:
            return
        if self._active_thinking_key_by_conversation.get(key[0]) != key:
            return
        expected = self._turn_binding_by_key.get(key)
        if not isinstance(expected, dict) or any(
            str((payload or {}).get(name) or "")
            != str(expected.get(name) or "")
            for name in (
                "conversation_id", "request_id", "turn_id", "run_id",
                "provider_id", "model_id", "effective_reasoning",
            )
        ):
            return
        if key in self._terminal_thinking_keys:
            return
        self.chat_execution_cancel_requested.emit(dict(payload))

    def reject_chat_execution_cancellation(self, payload: dict) -> None:
        if not self._stream_binding_is_current(payload):
            return
        key = _ChatPage._binding_key(payload)
        if key in self._cancelled_thinking_keys or key in self._terminal_thinking_keys:
            return
        trace = self._chat._thinking_widgets.get(key)
        if trace is not None and trace.reject_cancel_request():
            self._chat._sync_send_state()
            self._chat.show_notice(i18n.t("chat.stop_failed"))

    def confirm_chat_execution_cancellation(
        self, payload: dict, *, discard_stream: bool = False,
    ) -> bool:
        """Apply Stop presentation only after the durable intent was accepted."""

        key = _ChatPage._binding_key(payload)
        if key is None:
            return False
        show_stop_notice = (
            discard_stream and self._chat._stream_key == key
            and self._active_conversation_id == key[0]
            and key not in self._stop_notice_keys
        )
        active_key = self._active_thinking_key_by_conversation.get(key[0])
        if active_key != key and not (
            active_key is None and show_stop_notice and key in self._retired_thinking_keys
        ):
            return False
        expected = self._turn_binding_by_key.get(key)
        if not isinstance(expected, dict) or any(
            str((payload or {}).get(name) or "")
            != str(expected.get(name) or "")
            for name in (
                "conversation_id", "request_id", "turn_id", "run_id",
                "provider_id", "model_id", "effective_reasoning",
            )
        ):
            return False
        self._cancelled_thinking_keys.add(key)
        self._terminal_thinking_keys.add(key)
        self._chat.tombstone_cancelled_turn(payload)
        if show_stop_notice:
            self._stop_notice_keys.add(key)
            self._chat.cancel_assistant_stream(flush=False)
        projected = dict(self._thinking_by_key.get(key) or payload)
        projected["cancel_requested"] = True
        projected["terminal"] = True
        projected["status"] = "cancelled"
        self._thinking_by_key[key] = projected
        safe = self._thinking_safe_by_key.get(key)
        if isinstance(safe, dict):
            safe["cancel_requested"] = True
            safe["terminal"] = True
            safe["cancelled_terminal"] = True
        self._active_thinking_key_by_conversation.pop(key[0], None)
        # The exact cancelled turn remains durable/historical, but it no
        # longer owns the active conversation or composer.  This local release
        # is intentionally tied to the committed tombstone, not the earlier
        # optimistic Stop tap.
        self.set_conversation_busy(key[0], False)
        if show_stop_notice:
            self._chat.append_message("assistant", i18n.t("chat.stopped"))
        return True

    def _apply_current_activity(self) -> None:
        active_id = self._active_conversation_id
        key = self._active_thinking_key_by_conversation.get(active_id or "")
        payload = self._thinking_by_key.get(key) if key is not None else None
        if key is not None:
            binding = self._turn_binding_by_key.get(key)
            if isinstance(binding, dict):
                self._chat.begin_turn(dict(binding))
        if payload is not None:
            self._chat.set_thinking_trace(payload)

    def show_conversation_busy_notice(self) -> None:
        self._chat.show_notice(_ChatPage._BUSY_TEXT)

    def _show_conversation_delete_notice(self, message: str) -> None:
        if self._stack.currentIndex() == self.PAGE_CONVS:
            self._convs.show_notice(message)
        else:
            self._chat.show_notice(message)

    def show_conversation_delete_busy(
        self, *, count: int = 1, bulk: bool = False,
    ) -> None:
        key = (
            "conversations.bulk_delete_busy" if bulk
            else "conversations.delete_busy"
        )
        self._show_conversation_delete_notice(i18n.t(key, count=count))

    def set_optimistic_conversation_deletions(
        self, conv_ids, hidden: bool, *, snapshot: dict | None = None,
        revision: int = 0,
    ) -> None:
        self._convs.set_optimistic_hidden(
            conv_ids, hidden, snapshot=snapshot, revision=revision,
        )

    def conversation_snapshot(self) -> dict:
        return self._convs.conversation_snapshot()

    def visible_conversation_ids(self) -> list[str]:
        return self._convs.visible_conversation_ids()

    def show_conversation_delete_failed(self, error: str = "") -> None:
        key = {
            "project_index_unavailable": "conversations.incomplete",
            "history_incomplete": "conversations.incomplete",
            "folder_count_changed": "conversations.selection_changed",
            "ungrouped_count_changed": "conversations.selection_changed",
            "conversation_not_found": "conversations.delete_missing",
            "conversation_id_ambiguous": "conversations.delete_identity_conflict",
            "conversation_identity_mismatch": "conversations.delete_identity_conflict",
        }.get(error, "conversations.delete_failed")
        self._show_conversation_delete_notice(i18n.t(key))

    def show_conversation_delete_in_progress(self) -> None:
        self._show_conversation_delete_notice(
            i18n.t("conversations.delete_in_progress")
        )

    def show_conversation_delete_none(self) -> None:
        self._show_conversation_delete_notice(
            i18n.t("conversations.bulk_delete_none")
        )

    def set_current_model(
        self,
        model_id: str | None,
        provider: str | None = None,
    ) -> None:
        self._models.set_current(model_id, provider)
        if self._chat._directives.model_override is None:
            self._chat._slash_palette.set_context(
                locale=i18n.get_language(),
                provider_id=provider or "",
                conversation_id=self._chat._draft_context or "",
            )

    @Slot(list)
    def set_remote_models(self, remote: list) -> None:
        self._model_remote_models = [
            dict(item) for item in remote or [] if isinstance(item, dict)
        ]
        self._settings.set_remote_models(remote)
        self._refresh_model_inventory()

    def _on_api_keys_saved(self, keys: dict) -> None:
        self._refresh_model_inventory(keys)
        self.api_keys_saved.emit(dict(keys or {}))

    def _on_chatgpt_status_changed(self, status: dict) -> None:
        self._model_account_status = dict(status or {})
        # Kept for the focused account-panel contract tests and selection side
        # effect; rendering itself consumes only the canonical inventory below.
        self._models._account_status = dict(status or {})
        self._refresh_model_inventory()
        self.chatgpt_status_changed.emit(dict(status or {}))

    def _refresh_model_inventory(self, keys: dict | None = None) -> None:
        """Rebuild one non-blocking cached inventory and distribute it."""
        try:
            raw_models = list(get_all_models(
                remote_models=self._model_remote_models
            ))
        except Exception:
            raw_models = []
        try:
            key_snapshot = dict(keys) if isinstance(keys, dict) else load_api_keys()
            configured = configured_api_providers(key_snapshot)
        except Exception:
            configured = set()
        self._model_inventory = build_model_inventory(
            raw_models,
            configured,
            self._model_account_status,
        )
        self._models.set_inventory(self._model_inventory)
        self._chat._slash_palette.set_model_inventory(self._model_inventory)

    def _request_local_models_refresh(self) -> None:
        refresh_local_models_async(self._publish_local_models)

    def _rescan_local_models(self) -> None:
        self._models._rescan.setEnabled(False)
        refresh_local_models_async(self._publish_local_models, force=True)

    def _request_remote_catalogue(self) -> None:
        from osia.models import discover_models_async

        discover_models_async(self._remote_catalogue_ready.emit)

    def _refresh_remote_if_due(self) -> None:
        from osia.models import remote_refresh_due

        if remote_refresh_due():
            self._request_remote_catalogue()

    def _publish_local_models(self, models: list) -> None:
        self._local_models_ready.emit(list(models))

    @Slot(list)
    def _apply_local_models(self, _models: list) -> None:
        self._models._rescan.setEnabled(True)
        self._settings._apply_local_models_snapshot()
        self._refresh_model_inventory()
        self._sync_model_selection()

    def _sync_model_selection(self) -> None:
        provider, model = current_model_pair(load_settings())
        if (model or None, provider or None) != (self._models._current_model, self._models._current_provider):
            self.set_current_model(model or None, provider or None)

    # ── Internal handlers ─────────────────────────────────────────────────

    def _retranslate_nav(self) -> None:
        for btn in self._nav_buttons.values():
            tip_key = getattr(btn, "_tip_key", None)
            if tip_key:
                label = i18n.t(tip_key)
                btn.setToolTip(label)
                btn.setAccessibleName(label)

    def _apply_current_busy(self) -> None:
        active_id = self._active_conversation_id
        self._chat.set_busy(
            bool(active_id and active_id in self._busy_conversation_ids)
        )
        if active_id:
            key = self._active_thinking_key_by_conversation.get(active_id)
            self._chat.set_tool_status(self._tool_status_by_turn.get(key, ""))
        self._apply_current_activity()

    def _switch_page(self, page_idx: int) -> None:
        if self._stack.currentIndex() == page_idx:
            return
        if page_idx == self.PAGE_CONVS:
            # Start the read as soon as the user requests history. The old
            # page is still visible while we capture the transition frame.
            self._convs.request_snapshot(opening=True)
        self._motion.settle()
        # Keep the existing instantaneous window resize: moving controls during
        # a width tween used to swallow Settings clicks (WOR-48).
        self._animate_width(
            POPUP_W_WIDE if page_idx == self.PAGE_SETTINGS else POPUP_W
        )
        self.layout().activate()
        self._page_transition.capture()
        self._stack.setCurrentIndex(page_idx)
        self._page_transition.start()

    def _on_nav_clicked(self, page_idx: int) -> None:
        with perf_timer(f"nav -> page {page_idx}"):
            if self._stack.currentIndex() == page_idx:
                return
            self._switch_page(page_idx)
            if page_idx == self.PAGE_OSIA:
                self._osia.refresh()

    def _on_new_conv(self) -> None:
        self.new_conversation.emit()
        self.show_chat()

    def _on_open_conv(self, conv_id: str) -> None:
        self.open_conversation.emit(conv_id)
        self.show_chat()

    def _on_model_selected(self, model_id: str, provider: str) -> None:
        self.model_changed.emit(model_id, provider)
        # Show the new selection state immediately.
        self._models.set_current(model_id, provider)

    # ── Dragging (WOR-74) ─────────────────────────────────────────────────
    # Buttons, inputs and list rows accept their own mouse presses, so any
    # press that reaches the popup itself is on an "empty" area — dragging
    # there moves the whole window. The stacked pages have no drag handlers of
    # their own: an empty-area press propagates up to here, so the window is
    # dragged the same way from every page.
    #
    # The move is delegated to the OS/compositor via QWindow.startSystemMove()
    # — the popup NEVER moves or repaints itself during a drag. The previous
    # implementation moved the window by hand (self.move() + repaint) on every
    # mouse-move; on this frameless + WA_TranslucentBackground + always-on-top
    # window that flooded the GUI thread and ultimately crashed Qt's C++ layer
    # (Windows fatal access violation 0xC0000005 in mouseMoveEvent), worst at
    # the 640px Settings width. startSystemMove hands the ENTIRE drag to the OS:
    # zero per-event move()/update() on the GUI thread → no repaint flood, no
    # capsule expose storm, no crash. There is therefore no mouseMoveEvent /
    # mouseReleaseEvent override and no Python-side drag state to track or clean
    # up — the OS ends the move on button release by itself.

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Don't let an in-flight width tween fight the drag — settle it
            # before handing the move to the OS.
            self._finish_width_anim()
            # WOR-74: delegate the drag to the OS instead of moving the window
            # by hand. Guard windowHandle(): it is None until the native window
            # exists (the popup is always shown before it can be dragged, so in
            # practice it is non-None here).
            wh = self.windowHandle()
            if wh is not None:
                wh.startSystemMove()
            event.accept()
            return
        super().mousePressEvent(event)

    # ── Painting ──────────────────────────────────────────────────────────

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Wipe the entire widget (corners + shadow margin) to fully
        # transparent each frame before repainting. Without this, the
        # semi-transparent background wash accumulates residue
        # on the translucent window (ghost rectangles, drag smear, and a
        # stale settings detail page that swallows the first category click).
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        # The card sits inside the SHADOW_MARGIN band; on non-Windows the band
        # holds the hand-painted drop shadow drawn just below. Inset by
        # SHADOW_MARGIN so its edges stay inside the widget.
        card = self.rect().adjusted(
            SHADOW_MARGIN, SHADOW_MARGIN, -SHADOW_MARGIN - 1, -SHADOW_MARGIN - 1
        )

        # Manual soft drop shadow — replaces the removed QGraphicsDropShadowEffect.
        # Several concentric rounded-rect OUTLINES expand outward from the card and
        # fade to transparent, offset down so the light reads from above. Stroked
        # (not filled) so the translucent card body is never darkened. It is drawn
        # into the backing store, which the transparent clear above wipes every
        # frame → moving/resizing leaves no ghost rectangles.
        #
        # WOR-74: the window is dragged via the OS (startSystemMove), which moves
        # the existing backing store — paintEvent no longer fires per mouse-move
        # during a drag, so there is no repaint flood to optimise against and the
        # old drag-time shadow-skip branch is gone. WOR-237 disables only these
        # external rings on Windows; other platforms keep the established paint.
        # The transparent clear at the top still wipes the entire widget rect.
        if _PAINT_EXTERNAL_WINDOW_SHADOW:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for i in range(SHADOW_LAYERS, 0, -1):
                frac = (i - 1) / (SHADOW_LAYERS - 1)   # 0 = inner, 1 = outer
                alpha = int(round(SHADOW_ALPHA * (1.0 - frac)))
                spread = (i - 1) * SHADOW_STEP
                pen = QPen(QColor(0, 0, 0, alpha))
                pen.setWidthF(2.0)
                painter.setPen(pen)
                ring = QRectF(
                    card.x() + 0.5 - spread,
                    card.y() + 0.5 - spread + SHADOW_DY,
                    card.width() + spread * 2,
                    card.height() + spread * 2,
                )
                ring_path = QPainterPath()
                ring_path.addRoundedRect(ring, RADIUS + spread, RADIUS + spread)
                painter.drawPath(ring_path)

        # The glass card itself, painted ON TOP of the shadow.
        path = QPainterPath()
        path.addRoundedRect(
            card.x() + 0.5, card.y() + 0.5,
            card.width(), card.height(),
            RADIUS, RADIUS,
        )
        palette = self._theme.palette
        painter.fillPath(path, palette.color("background", 125))
        painter.fillPath(path, palette.color("glass", 85))
        painter.end()

    # ── Style ─────────────────────────────────────────────────────────────

    def _apply_style(self) -> None:
        self.setStyleSheet(themed_stylesheet("""
            QWidget {
                color: #e8e6f0;
                font-family: -apple-system, "Segoe UI", "SF Pro Text",
                             "Helvetica Neue", sans-serif;
            }

            /* Shared state affordances never change a widget's box metrics. */
            QPushButton:focus {
                outline: none;
                border-color: rgba(196, 181, 245, 0.72);
            }
            QPushButton:pressed {
                color: #e8e6f0;
            }
            QPushButton:enabled:hover {
                background-color: rgba(196, 181, 245, 0.18);
            }

            QPushButton#closeBtn {
                background: transparent;
                color: rgba(232, 230, 240, 0.7);
                border: 1px solid transparent;
                border-radius: 8px;
                font-size: 15px;
            }
            QPushButton#closeBtn:hover {
                background: rgba(196, 181, 245, 0.16);
                color: #e8e6f0;
            }
            QPushButton#closeBtn:focus {
                border-color: transparent;
                color: #c4b5f5;
            }

            /* Panels ─────────────────────────────────────────────────── */
            QLabel#panelTitle {
                font-size: 19px;
                font-weight: 600;
            }
            QLabel#panelSub {
                font-size: 11px;
                color: #9d9aad;
            }
            QLabel#panelEmpty {
                color: #9d9aad;
                font-size: 12px;
                padding: 30px 10px;
            }
            QLabel#themeDot {
                background: #c4b5f5;
                border-radius: 4px;
            }
            QFrame#updateBanner {
                background: rgba(196, 181, 245, 0.12);
                border: none;
                border-radius: 10px;
            }
            QFrame#majorUpdateBanner {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 rgba(139, 92, 255, 0.22),
                    stop:0.52 rgba(88, 86, 170, 0.13),
                    stop:1 rgba(52, 216, 255, 0.18));
                border: none;
                border-radius: 10px;
            }
            QFrame#publicBetaUpdateBanner {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 rgba(237, 139, 71, 0.24),
                    stop:1 rgba(255, 212, 121, 0.15));
                border: none;
                border-radius: 10px;
            }
            QFrame#publicBetaUpdateBanner QPushButton {
                border: 1px solid rgba(255, 196, 122, 0.50);
                border-radius: 8px;
                background: rgba(38, 22, 15, 0.58);
                color: #fff2df;
                font-size: 11px;
                padding: 5px 9px;
            }
            QFrame#publicBetaUpdateBanner QPushButton:hover,
            QFrame#publicBetaUpdateBanner QPushButton:focus {
                background: rgba(97, 58, 32, 0.68);
                border-color: #ffd479;
            }
            QFrame#publicBetaUpdateBanner QPushButton#primaryBtn {
                background: #ffd479;
                color: #29170e;
            }
            QFrame#publicBetaUpdateBanner QPushButton#primaryBtn:hover,
            QFrame#publicBetaUpdateBanner QPushButton#primaryBtn:focus {
                background: #ffe5a3;
            }
            QLabel#updateBannerText {
                color: #f8f6ff;
                font-size: 11px;
                font-weight: 600;
            }
            QProgressBar#updateBannerProgress {
                min-height: 4px;
                max-height: 4px;
                background: rgba(196, 181, 245, 0.16);
                border: none;
                border-radius: 2px;
            }
            QProgressBar#updateBannerProgress::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 #8b5cff, stop:1 #34d8ff);
                border-radius: 2px;
            }
            QFrame#publicBetaUpdateBanner QProgressBar#updateBannerProgress::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 #ed8b47, stop:1 #ffd479);
            }

            QScrollArea#chatScroll, QScrollArea#panelScroll,
            QScrollArea#conversationScroll, QScrollArea#settingsScroll,
            QWidget#chatHost, QWidget#panelHost {
                background: transparent;
                border: none;
            }
            /* The scroll-area viewport + its host pick up an opaque grey
               palette background AND a 1px frame by default — force every
               layer (viewport + host) back to transparent with no border so
               panels sit on the app's dark #0d0b12 glass and no stray rule
               shows through when the list is empty and no rows cover it. */
            QScrollArea#chatScroll > QWidget > QWidget,
            QScrollArea#panelScroll > QWidget > QWidget,
            QScrollArea#conversationScroll > QWidget > QWidget,
            QScrollArea#settingsScroll > QWidget > QWidget {
                background: transparent;
                border: none;
            }

            QListWidget#settingsNav {
                background: rgba(13, 11, 18, 0.48);
                border: none;
                border-radius: 13px;
                padding: 4px;
                outline: 0;
                font-size: 12px;
            }
            QListWidget#settingsNav::item {
                color: rgba(232, 230, 240, 0.78);
                padding: 8px 7px;
                margin: 1px 0;
                border: none;
                border-radius: 8px;
            }
            QListWidget#settingsNav::item:hover {
                background: rgba(196, 181, 245, 0.08);
                color: #e8e6f0;
            }
            QListWidget#settingsNav::item:selected {
                background: rgba(196, 181, 245, 0.16);
                color: #c4b5f5;
            }
            QLabel#settingsCategoryTitle {
                color: #c4b5f5;
                font-size: 14px;
                font-weight: 600;
                padding: 2px 3px;
            }

            /* Chat ───────────────────────────────────────────────────── */
            QFrame#msgBubble {
                border: none;
                border-radius: 14px;
                padding: 0px;
            }
            QFrame#msgBubble[role="user"] {
                background: rgba(196, 181, 245, 0.16);
                border-bottom-right-radius: 5px;
            }
            QFrame#msgBubble[role="assistant"] {
                background: #13111a;
                border-bottom-left-radius: 5px;
            }
            QFrame#msgBubble[error="true"] {
                background: rgba(220, 80, 80, 0.17);
            }
            QLabel#msgText, QTextBrowser#msgText {
                color: #e8e6f0;
                font-size: 14px;
                background: transparent;
                border: none;
                padding: 0px;
                selection-background-color: #c4b5f5;
                selection-color: #0d0b12;
            }
            QFrame#chatThinkingTrace {
                background: transparent;
                border: none;
            }
            QPushButton#chatThinkingToggle {
                background: transparent;
                border: none;
                color: rgba(192, 189, 202, 0.82);
                padding: 2px 1px;
                font-size: 11px;
                font-weight: 600;
                text-align: left;
            }
            QPushButton#chatThinkingToggle:hover,
            QPushButton#chatThinkingToggle:focus {
                color: rgba(196, 181, 245, 0.96);
                background: rgba(196, 181, 245, 0.035);
                border-radius: 4px;
            }
            QTextEdit#chatThinkingDetail {
                color: rgba(192, 189, 202, 0.76);
                background: transparent;
                border: none;
                padding: 3px 7px;
                font-size: 10px;
            }
            QFrame#inputWrap {
                background: rgba(19, 17, 26, 0.34);
                border: none;
                border-radius: 13px;
            }
            QFrame#inputWrap:hover {
                background: rgba(19, 17, 26, 0.48);
            }
            QTextEdit#chatInput {
                background: transparent;
                border: none;
                color: #e8e6f0;
                font-size: 14px;
                padding: 11px 4px;
            }
            QPushButton#iconBtn, QPushButton#sendBtn {
                border: none;
                border-radius: 8px;
                padding: 0px;
            }
            QPushButton#iconBtn {
                background: rgba(19, 17, 26, 0.60);
                color: rgba(232, 230, 240, 0.8);
            }
            QPushButton#iconBtn:focus {
                background: rgba(196, 181, 245, 0.15);
            }
            QPushButton#iconBtn:hover {
                background: rgba(196, 181, 245, 0.24);
                color: #e8e6f0;
            }
            QPushButton#iconBtn:pressed {
                background: rgba(196, 181, 245, 0.34);
            }
            QPushButton#sendBtn {
                background: rgba(196, 181, 245, 0.72);
                color: #0d0b12;
            }
            QPushButton#sendBtn:focus {
                background: rgba(196, 181, 245, 0.84);
            }
            QPushButton#sendBtn:hover {
                background: rgba(196, 181, 245, 0.96);
            }
            QPushButton#sendBtn:pressed {
                background: rgba(196, 181, 245, 0.66);
                color: #0d0b12;
            }
            /* Disabled composer controls stay visually inactive. */
            QPushButton#iconBtn:disabled, QPushButton#sendBtn:disabled {
                background: rgba(19, 17, 26, 0.36);
                color: #858291;
            }
            QTextEdit#chatInput:disabled {
                color: #858291;
            }
            QLabel#chatNotice {
                color: rgba(232, 230, 240, 0.72);
                font-size: 11px;
                padding: 0 2px 2px 2px;
            }
            QFrame#slashPalette, QFrame#slashStatusCard {
                background: #13111a;
                border-radius: 12px;
            }
            QDialog#slashStatusDialog {
                background: #0f0d16;
            }
            QScrollArea#slashStatusScroll, QWidget#slashStatusContent {
                background: transparent;
                border: none;
            }
            QLabel#slashStatusHeading {
                font-size: 18px;
                font-weight: 600;
            }
            QLabel#slashStatusLabel {
                color: rgba(232, 230, 240, 0.68);
            }
            QPushButton#slashStatusClose {
                background: rgba(196, 181, 245, 0.14);
                border: none;
                border-radius: 8px;
                padding: 7px 14px;
            }
            QPushButton#slashStatusClose:hover {
                background: rgba(196, 181, 245, 0.25);
            }
            QLabel#slashPaletteTitle {
                background: transparent;
                color: #c4b5f5;
                font-weight: 600;
                padding: 2px 5px;
            }
            QLineEdit#slashPaletteSearch {
                background: #0f0d16;
                border: 1px solid transparent;
                border-radius: 8px;
                padding: 6px 8px;
            }
            QLineEdit#slashPaletteSearch:focus {
                border-color: rgba(196, 181, 245, 0.50);
            }
            QListWidget#slashPaletteList {
                background: transparent;
                border: none;
                outline: none;
            }
            QListWidget#slashPaletteList::item {
                padding: 4px 8px;
                border-radius: 7px;
            }
            QListWidget#slashPaletteList::item:hover {
                background: rgba(196, 181, 245, 0.10);
            }
            QListWidget#slashPaletteList::item:selected {
                background: rgba(196, 181, 245, 0.18);
                color: #e8e6f0;
            }
            QListWidget#slashPaletteList::item:disabled {
                color: rgba(232, 230, 240, 0.58);
            }
            QScrollArea#attachmentScroll, QWidget#attachmentHost {
                background: transparent;
                border: none;
            }
            QFrame#attachmentChip {
                background: rgba(196, 181, 245, 0.07);
                border: none;
                border-radius: 8px;
            }
            QFrame#attachmentChip[validation="error"] {
                background: rgba(220, 80, 80, 0.20);
            }
            QLabel#attachmentKind {
                color: #c4b5f5;
                font-size: 8px;
                font-weight: 700;
                background: transparent;
            }
            QLabel#attachmentName {
                color: #e8e6f0;
                font-size: 11px;
                background: transparent;
            }
            QLabel#attachmentSize {
                color: rgba(232, 230, 240, 0.58);
                font-size: 9px;
                background: transparent;
            }
            QPushButton#attachmentRemove {
                color: rgba(232, 230, 240, 0.72);
                background: transparent;
                border: none;
                border-radius: 6px;
                padding: 0px;
                font-size: 16px;
            }
            QPushButton#attachmentRemove:hover,
            QPushButton#attachmentRemove:focus {
                color: #e8e6f0;
                background: rgba(196, 181, 245, 0.18);
            }

            /* Bottom nav (icons are painted by _NavButton) ───────────── */
            QPushButton#navBtn {
                background: transparent;
                border: none;
            }

            /* Conversations list ────────────────────────────────────── */
            QPushButton#convRow {
                background: #0f0d16;
                border: none;
                border-radius: 12px;
            }
            QPushButton#convRow[active="true"] {
                background: rgba(196, 181, 245, 0.13);
            }
            QPushButton#convRow:focus {
                background: rgba(196, 181, 245, 0.14);
            }
            QPushButton#convRow:hover {
                background: rgba(196, 181, 245, 0.19);
            }
            QPushButton#convRow[active="true"]:focus {
                background: rgba(196, 181, 245, 0.21);
            }
            QPushButton#convRow[active="true"]:hover {
                background: rgba(196, 181, 245, 0.29);
            }
            QPushButton#folderRow {
                background: rgba(196, 181, 245, 0.10);
                border: none;
                border-radius: 10px;
            }
            QPushButton#folderRow:hover, QPushButton#folderRow:focus {
                background: rgba(196, 181, 245, 0.22);
            }
            QPushButton#folderRow:pressed {
                background: rgba(196, 181, 245, 0.34);
            }
            QLabel#folderTitle {
                font-size: 12px;
                font-weight: 700;
                color: #e8e6f0;
            }
            QLabel#folderCount, QLabel#folderSectionLabel {
                font-size: 10px;
                color: #9d9aad;
            }
            QPushButton#convRename,
            QPushButton#convMove, QPushButton#convActionDel {
                background: rgba(196, 181, 245, 0.08);
                border: none;
                border-radius: 8px;
                color: #e8e6f0;
            }
            QPushButton#folderMenu, QPushButton#convMore {
                background: transparent;
                border: none;
                border-radius: 8px;
                color: rgba(232, 230, 240, 0.76);
            }
            QPushButton#folderMenu:hover, QPushButton#convMore:hover {
                background: rgba(196, 181, 245, 0.22);
                color: #e8e6f0;
            }
            QPushButton#folderMenu:focus, QPushButton#convMore:focus {
                background: rgba(196, 181, 245, 0.16);
                color: #c4b5f5;
            }
            QPushButton#folderMenu:hover:focus, QPushButton#convMore:hover:focus,
            QPushButton#folderMenu:pressed, QPushButton#convMore:pressed {
                background: rgba(196, 181, 245, 0.30);
                color: #e8e6f0;
            }
            QPushButton#convRename:hover, QPushButton#convRename:focus,
            QPushButton#convMove:hover, QPushButton#convMove:focus {
                background: rgba(196, 181, 245, 0.22);
            }
            QPushButton#convRename:pressed,
            QPushButton#convMove:pressed {
                background: rgba(196, 181, 245, 0.34);
            }
            QPushButton#convRename:disabled, QPushButton#convMove:disabled,
            QPushButton#convActionDel:disabled {
                background: rgba(133, 130, 145, 0.10);
                color: #858291;
            }
            QLabel#convTitle {
                font-size: 14px;
                font-weight: 600;
            }
            QLabel#convSub {
                font-size: 11px;
                color: #9d9aad;
            }
            QPushButton#convDel {
                background: rgba(196, 181, 245, 0.04);
                border: 1px solid rgba(196, 181, 245, 0.12);
                color: rgba(232, 230, 240, 0.6);
                border-radius: 13px;
                font-size: 11px;
            }
            QPushButton#convDel:hover {
                background: rgba(220, 80, 80, 0.25);
                border: 1px solid rgba(220, 80, 80, 0.6);
                color: #ffffff;
            }
            QPushButton#convActionDel:hover, QPushButton#convActionDel:focus {
                background: rgba(220, 80, 80, 0.25);
                color: #e8e6f0;
            }
            QPushButton#convActionDel:pressed {
                background: rgba(220, 80, 80, 0.42);
                color: #e8e6f0;
            }

            /* Model panel — provider grid ───────────────────────────── */
            QPushButton#backBtn {
                background: rgba(196, 181, 245, 0.05);
                border: 1px solid rgba(196, 181, 245, 0.12);
                border-radius: 10px;
                padding: 8px 16px;
                font-size: 12px;
                color: rgba(232, 230, 240, 0.85);
            }
            QPushButton#backBtn:hover {
                background: rgba(196, 181, 245, 0.18);
                border: 1px solid rgba(196, 181, 245, 0.45);
                color: #e8e6f0;
            }
            QFrame#provGridCard {
                background: #0f0d16;
                border: none;
                border-radius: 12px;
            }
            QFrame#provGridCard:hover {
                background: #13111a;
            }
            QLabel#provGridName {
                font-size: 13px;
                font-weight: 600;
            }
            QLabel#provGridCount {
                font-size: 11px;
                color: #9d9aad;
            }

            /* Model list ────────────────────────────────────────────── */
            QLabel#modelGroup {
                font-size: 11px;
                font-weight: 600;
                color: rgba(196, 181, 245, 0.85);
                letter-spacing: 1.5px;
                text-transform: uppercase;
                padding: 8px 2px 2px 2px;
            }
            QFrame#modelRow {
                background: #0f0d16;
                border: none;
                border-radius: 12px;
            }
            QFrame#modelRow:hover {
                background: #13111a;
            }
            QFrame#modelRow[active="true"] {
                background: rgba(196, 181, 245, 0.19);
            }
            QLabel#modelProv {
                color: rgba(196, 181, 245, 0.85);
                font-size: 10px;
                font-weight: 700;
                letter-spacing: 1px;
            }
            QLabel#modelName {
                font-size: 13px;
                font-weight: 500;
            }
            QLabel#modelSub {
                font-size: 11px;
                color: #9d9aad;
            }
            QLabel#modelReasoningChip {
                color: rgba(196, 181, 245, 0.82);
                font-size: 10px;
                padding-top: 2px;
            }
            QPushButton#modelReasoning {
                background: rgba(196, 181, 245, 0.06);
                border: 1px solid rgba(196, 181, 245, 0.16);
                border-radius: 10px;
                padding: 0;
            }
            QPushButton#modelReasoning:hover {
                background: rgba(196, 181, 245, 0.14);
                border: 1px solid rgba(196, 181, 245, 0.34);
            }
            QPushButton#modelReasoning[selected="true"] {
                background: rgba(196, 181, 245, 0.16);
                border: 1px solid rgba(196, 181, 245, 0.44);
            }
            QPushButton#modelReasoning[selected="true"]:hover {
                background: rgba(196, 181, 245, 0.28);
            }
            QPushButton#modelUse {
                background: rgba(196, 181, 245, 0.18);
                border: 1px solid rgba(196, 181, 245, 0.40);
                color: #e8e6f0;
                border-radius: 10px;
                padding: 8px 16px;
                font-size: 11px;
            }
            QPushButton#modelUse:hover {
                background: rgba(196, 181, 245, 0.35);
            }
            QPushButton#modelUse:disabled {
                background: rgba(196, 181, 245, 0.22);
                border: 1px solid rgba(196, 181, 245, 0.5);
                color: rgba(232, 230, 240, 0.7);
            }

            /* Settings sections ─────────────────────────────────────── */
            QFrame#section {
                background: #13111a;
                border: none;
                border-radius: 14px;
            }
            QDialog#onboardingDialog {
                background: #0d0b12;
                color: #e8e6f0;
            }
            QStackedWidget#onboardingStack, QFrame#historyHost {
                background: transparent;
                border: none;
            }
            QFrame#releaseCard {
                background: #13111a;
                border: 1px solid rgba(157, 154, 173, 0.20);
                border-radius: 10px;
            }
            QFrame#majorUpdateCard, QFrame#publicBetaUpdateCard {
                background: transparent;
                border: none;
                border-radius: 11px;
            }
            QScrollArea#memoryEditorScroll,
            QScrollArea#memoryEditorScroll > QWidget,
            QScrollArea#memoryEditorScroll > QWidget > QWidget,
            QScrollArea#releaseNotesScroll,
            QScrollArea#releaseNotesScroll > QWidget,
            QScrollArea#releaseNotesScroll > QWidget > QWidget {
                background: transparent;
                border: none;
            }
            QLabel#releaseVersion {
                color: #e8e6f0;
                font-size: 13px;
                font-weight: 600;
            }
            QLabel#releaseBadge, QLabel#publicBetaReleaseBadge {
                background: rgba(196, 181, 245, 0.16);
                border: none;
                border-radius: 8px;
                color: #c4b5f5;
                padding: 2px 7px;
                font-size: 10px;
            }
            QLabel#publicBetaReleaseBadge {
                background: rgba(237, 139, 71, 0.20);
                color: #ffd479;
            }
            QPushButton#themeChoice {
                background: rgba(196, 181, 245, 0.04);
                border: none;
                border-radius: 9px;
                padding: 6px 8px;
                color: #e8e6f0;
                font-size: 11px;
                text-align: left;
            }
            QPushButton#themeChoice:hover, QPushButton#themeChoice:focus {
                background: rgba(196, 181, 245, 0.12);
            }
            QPushButton#themeChoice:checked {
                background: rgba(196, 181, 245, 0.24);
            }
            QPushButton#themeChoice:checked:hover {
                background: rgba(196, 181, 245, 0.34);
            }
            QLabel#sectionTitle {
                font-size: 15px;
                font-weight: 600;
            }
            QLabel#sectionSub {
                font-size: 12px;
                color: rgba(232, 230, 240, 0.88);
            }
            QLabel#sectionDesc {
                font-size: 12px;
                color: #9d9aad;
            }
            QLabel#fieldLabel {
                font-size: 12px;
                color: #9d9aad;
            }
            QLabel#startupLabel {
                font-size: 12px;
                color: rgba(232, 230, 240, 0.85);
            }
            QLabel#statusDot {
                border-radius: 5px;
                background: rgba(180, 180, 180, 0.4);
            }
            QLabel#statusDot[state="running"] {
                background: #c4b5f5;
            }
            QLabel#statusDot[state="stopped"] {
                background: rgba(180, 180, 180, 0.4);
            }
            QLabel#statusDot[state="error"] {
                background: rgba(196, 181, 245, 0.55);
            }

            /* Provider card (compact configuration row) ─────────────── */
            QFrame#providerCard {
                background: #0f0d16;
                border: none;
                border-radius: 12px;
            }
            QLabel#providerName {
                font-size: 13px;
                font-weight: 600;
            }
            QLabel#providerSub {
                font-size: 11px;
                color: #9d9aad;
            }
            QLabel#infoBadge {
                background: rgba(196, 181, 245, 0.18);
                border: 1px solid #c4b5f5;
                border-radius: 7px;
                color: #c4b5f5;
                font-size: 9px;
                font-weight: 700;
            }
            QPushButton#infoBadge {
                background: rgba(196, 181, 245, 0.18);
                border: 1px solid #c4b5f5;
                border-radius: 9px;
                color: #c4b5f5;
                padding: 0px;
                font-size: 11px;
                font-weight: 700;
            }
            QPushButton#infoBadge:hover, QPushButton#infoBadge:focus {
                background: rgba(196, 181, 245, 0.30);
                border-color: #e8e6f0;
            }

            /* Mobile token + reveal dialog ──────────────────────────────── */
            QLabel#tokenMask {
                font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", "SF Mono", monospace;
                font-size: 13px;
                color: #e8e6f0;
                letter-spacing: 1px;
            }
            QLabel#warnLabel {
                color: #e0a23c;
                font-size: 11px;
            }
            /* Live API (Bloc 4) — violet info box: STT + TTS bypassed notice */
            QLabel#liveApiNotice {
                background: rgba(196, 181, 245, 0.14);
                border: none;
                border-radius: 10px;
                padding: 8px 10px;
                color: #c4b5f5;
                font-size: 11px;
            }
            QLabel#comingSoonPill {
                background: rgba(232, 230, 240, 0.06);
                border: none;
                border-radius: 9px;
                padding: 3px 8px;
                color: rgba(232, 230, 240, 0.58);
                font-size: 10px;
            }
            QFrame#dialogCard {
                background: #0f0d16;
                border: none;
                border-radius: 14px;
            }
            QLabel#dialogTitle {
                font-size: 14px;
                font-weight: 600;
                color: #e8e6f0;
            }
            /* Scheduled task controls use the settings palette. */
            QLineEdit#cronTitle {
                background: transparent;
                border: 1px solid transparent;
                border-radius: 8px;
                padding: 3px 4px;
                font-size: 13px;
                font-weight: 600;
            }
            QLineEdit#cronTitle:focus, QLineEdit#cronTitle:hover {
                background: rgba(196, 181, 245, 0.07);
                border-color: rgba(196, 181, 245, 0.40);
            }
            QPushButton#cronLink, QPushButton#cronStop, QTimeEdit#cronTime {
                background: rgba(196, 181, 245, 0.07);
                border: 1px solid transparent;
                border-radius: 9px;
                padding: 5px 8px;
                font-size: 12px;
                color: #e8e6f0;
            }
            QPushButton#cronLink { text-align: left; color: #c4b5f5; }
            QPushButton#cronStop { color: #e0a3a3; }
            QPushButton#cronStop:disabled { color: #9d9aad; }
            QPushButton#cronLink:hover, QPushButton#cronStop:hover,
            QPushButton#cronLink:focus, QPushButton#cronStop:focus,
            QTimeEdit#cronTime:focus {
                background: rgba(196, 181, 245, 0.14);
                border-color: rgba(196, 181, 245, 0.55);
            }
            QLabel#settingsError { color: #e0a3a3; font-size: 12px; }
            QLabel#cronStatus { font-size: 12px; color: #9d9aad; }
            QLabel#cronStatus[tone="active"] { color: #c4b5f5; }
            QLabel#cronStatus[tone="success"] { color: #6fcf97; }
            QLabel#cronStatus[tone="warning"] { color: #e0a23c; }
            QLabel#cronStatus[tone="error"] { color: #e0a3a3; }
            QScrollArea#convScroll {
                background: transparent;
                border: none;
            }
            QPushButton#convPick {
                background: rgba(196, 181, 245, 0.04);
                border: none;
                border-radius: 10px;
                padding: 6px 12px;          /* WOR-48: trimmed pill padding */
                color: #e8e6f0;
                font-size: 12px;
                text-align: left;
            }
            QPushButton#convPick:hover, QPushButton#convPick:focus {
                background: rgba(196, 181, 245, 0.18);
                color: #e8e6f0;
            }

            QPushButton#memoryDangerAction {
                background: transparent;
                border: none;
                color: rgba(232, 230, 240, 0.62);
                border-radius: 0px;
                padding: 4px 6px;
                font-size: 11px;
            }
            QPushButton#memoryDangerAction:hover {
                background: transparent;
                border: none;
                color: #ff6b6b;
            }
            QPushButton#memoryDangerAction:disabled {
                background: transparent;
                border: none;
                color: #858291;
            }

            QPushButton#ghostBtn {
                background: rgba(196, 181, 245, 0.05);
                border: 1px solid rgba(196, 181, 245, 0.12);
                border-radius: 10px;
                padding: 8px 16px;
                font-size: 11px;
                color: rgba(232, 230, 240, 0.85);
            }
            QPushButton#ghostBtn:hover {
                background: rgba(196, 181, 245, 0.18);
                border: 1px solid rgba(196, 181, 245, 0.45);
                color: #e8e6f0;
            }
            QPushButton#mcpAddButton {
                background: transparent; border: 1px solid transparent;
                border-radius: 7px; padding: 0; color: #e8e6f0; font-size: 20px;
            }
            QPushButton#mcpAddButton:hover, QPushButton#mcpAddButton:focus,
            QTabBar#mcpTransport::tab:selected {
                background: rgba(196, 181, 245, 0.16);
                border: 1px solid rgba(196, 181, 245, 0.38); border-radius: 7px;
            }
            QTabBar#mcpTransport::tab {
                background: transparent; color: #e8e6f0; padding: 4px 12px; margin-right: 4px;
                border: 1px solid transparent; border-radius: 7px;
            }
            QPushButton#hierarchyAction, QPushButton#hierarchyRemove {
                background: rgba(196, 181, 245, 0.06);
                border: 1px solid rgba(196, 181, 245, 0.16);
                border-radius: 8px;
                padding: 0;
            }
            QPushButton#hierarchyAction:hover, QPushButton#hierarchyAction:focus,
            QPushButton#hierarchyRemove:focus {
                background: rgba(196, 181, 245, 0.18);
                border-color: rgba(196, 181, 245, 0.45);
            }
            QPushButton#hierarchyRemove:hover {
                background: rgba(220, 80, 80, 0.16);
                border-color: rgba(220, 80, 80, 0.48);
            }
            QPushButton#hierarchyAction:disabled {
                background: transparent;
                border-color: rgba(196, 181, 245, 0.09);
            }
            QLabel#hierarchySaveNotice {
                color: #e0a3a3;
                font-size: 12px;
            }
            QPushButton#primaryBtn {
                background: rgba(196, 181, 245, 0.22);
                border: 1px solid rgba(196, 181, 245, 0.45);
                color: #e8e6f0;
                border-radius: 10px;
                padding: 8px 16px;
                font-size: 12px;
                font-weight: 500;
            }
            QPushButton#primaryBtn:hover {
                background: rgba(196, 181, 245, 0.36);
            }
            QPushButton#primaryBtn[conversationNew="true"] {
                border: none;
            }
            QPushButton#primaryBtn[conversationNew="true"]:focus {
                background: rgba(196, 181, 245, 0.36);
            }
            QPushButton#primaryBtn[conversationNew="true"]:hover {
                background: rgba(196, 181, 245, 0.43);
            }
            QPushButton#destructiveSecondaryBtn {
                background: rgba(220, 80, 80, 0.06);
                border: 1px solid rgba(220, 80, 80, 0.28);
                color: #e0a3a3;
                border-radius: 10px;
                padding: 8px 16px;
                font-size: 12px;
            }
            QPushButton#destructiveSecondaryBtn:hover,
            QPushButton#destructiveSecondaryBtn:focus {
                background: rgba(220, 80, 80, 0.14);
                border-color: rgba(220, 80, 80, 0.58);
            }
            QPushButton#destructiveSecondaryBtn:disabled {
                background: transparent;
                border-color: rgba(133, 130, 145, 0.24);
                color: #858291;
            }
            QPushButton#linkBtn {
                background: transparent;
                border: none;
                color: #9d9aad;
                font-size: 11px;
                text-decoration: underline;
            }
            QPushButton#linkBtn:hover {
                color: #e8e6f0;
            }

            QLineEdit#keyInput {
                background: rgba(196, 181, 245, 0.07);
                border: none;
                border-radius: 10px;
                padding: 6px 10px;
                color: #e8e6f0;
                font-size: 12px;
            }
            QLineEdit#keyInput:focus {
                background: rgba(196, 181, 245, 0.14);
            }
            /* Multi-line Markdown editor (OSIA personality + skills) ──── */
            QTextEdit#mdEditor {
                background: rgba(196, 181, 245, 0.07);
                border: none;
                border-radius: 10px;
                padding: 6px 10px;
                color: #e8e6f0;
                font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", "SF Mono", monospace;
                font-size: 12px;
                selection-background-color: rgba(196, 181, 245, 0.30);
            }
            QTextEdit#mdEditor:focus {
                background: rgba(196, 181, 245, 0.14);
            }
            QPushButton#saveBtn {
                background: rgba(196, 181, 245, 0.08);
                border: 1px solid rgba(196, 181, 245, 0.12);
                border-radius: 10px;
                padding: 8px 18px;
                color: #e8e6f0;
                font-size: 12px;
            }
            QPushButton#saveBtn:hover {
                background: rgba(196, 181, 245, 0.30);
                border: 1px solid rgba(196, 181, 245, 0.55);
            }
            QPushButton#saveBtn[saved="true"] {
                background: rgba(196, 181, 245, 0.35);
                border: 1px solid rgba(196, 181, 245, 0.85);
                color: #e8e6f0;
            }
            QPushButton#saveBtn[saved="true"]:hover {
                background: rgba(196, 181, 245, 0.45);
            }

            /* Dropdowns ─────────────────────────────────────────────── */
            QComboBox {
                background: rgba(196, 181, 245, 0.07);
                border: none;
                border-radius: 10px;
                padding: 6px 10px;
                color: #e8e6f0;
                font-size: 12px;
            }
            QComboBox:focus {
                background: rgba(196, 181, 245, 0.14);
            }
            QComboBox::drop-down {
                border: none;
                background: transparent;
                width: 20px;
            }
            QComboBox::down-arrow {
                image: none;
                width: 0;
                height: 0;
            }
            QComboBox#cronSchedule { padding: 6px 7px; }
            QComboBox#cronSchedule::drop-down { width: 2px; }
            QComboBox QAbstractItemView {
                background: #13111a;
                color: #e8e6f0;
                border: none;
                border-radius: 10px;
                selection-background-color: rgba(196, 181, 245, 0.30);
                font-size: 12px;
            }

            /* Opt the main reading panes into a slim, draggable scrollbar. */
            QScrollBar:vertical {
                background: transparent;
                width: 0px;
                margin: 0;
            }
            QScrollBar:horizontal {
                height: 4px;
            }
            QScrollBar::handle:vertical {
                background: transparent;
                border-radius: 0px;
                min-height: 0px;
            }
            QScrollBar::handle:vertical:hover {
                background: transparent;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0;
            }
            #chatScroll QScrollBar:vertical, #conversationScroll QScrollBar:vertical,
            #settingsScroll QScrollBar:vertical, #settingsNav QScrollBar:vertical {
                width: 2px;
            }
            #chatScroll QScrollBar::handle:vertical,
            #conversationScroll QScrollBar::handle:vertical,
            #settingsScroll QScrollBar::handle:vertical,
            #settingsNav QScrollBar::handle:vertical {
                background: rgba(196, 181, 245, 0.35);
                border: none;
                border-radius: 1px;
                min-height: 22px;
            }
            #chatScroll QScrollBar::handle:vertical:hover,
            #conversationScroll QScrollBar::handle:vertical:hover,
            #settingsScroll QScrollBar::handle:vertical:hover,
            #settingsNav QScrollBar::handle:vertical:hover {
                background: rgba(196, 181, 245, 0.62);
            }
            #chatScroll QScrollBar::handle:vertical:disabled,
            #conversationScroll QScrollBar::handle:vertical:disabled,
            #settingsScroll QScrollBar::handle:vertical:disabled {
                background: transparent;
            }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: transparent;
            }
        """, self._theme.palette))

    def _on_theme_changed(self, _key: str) -> None:
        self._apply_style()
        for nav_button in self._nav_buttons.values():
            nav_button.update()
        self.update()

    # ── Keys ──────────────────────────────────────────────────────────────

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._hide_animated()
            return
        super().keyPressEvent(event)


# ── Self-test ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import os
    import sys

    if sys.platform.startswith("linux"):
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

    app = QApplication(sys.argv)
    p = MainPopup()
    p.anchor_below_island()
    p.show()
    p.append_message("user", "Bonjour OSIA")
    p.append_message("assistant", "Salut ! Comment puis-je t'aider ?")
    sys.exit(app.exec())
