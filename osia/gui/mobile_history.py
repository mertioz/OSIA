"""Read-only, local projection in Settings → Connection / Mobile."""
from datetime import datetime
import threading

from PySide6.QtCore import QFileSystemWatcher, Qt, Signal, Slot
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from osia import i18n, timefmt
from osia.mobile_history import history_path, snapshot


def _label(text: str, style: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(style)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    return label


class MobileHistorySection(QFrame):
    _ready = Signal(object)
    _PAGE = 12

    def __init__(self):
        super().__init__()
        self.setObjectName("section")
        self._rows = []
        self._limit = self._PAGE
        self._busy = self._pending = False
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self.refresh)
        self._watcher.directoryChanged.connect(self.refresh)
        self._ready.connect(self._apply)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        self.title = _label("", "sectionTitle")
        self.message = _label("", "sectionDesc")
        self._cards = QVBoxLayout()
        self._cards.setSpacing(8)
        self.more = QPushButton()
        self.more.setObjectName("ghostBtn")
        self.more.clicked.connect(self._show_more)
        for label in (self.title, self.message):
            layout.addWidget(label)
        layout.addLayout(self._cards)
        layout.addWidget(self.more)
        self.retranslate()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        super().hideEvent(event)
        paths = self._watcher.directories() + self._watcher.files()
        if paths:
            self._watcher.removePaths(paths)

    @Slot()
    def check_presence(self):
        # Reuse the existing Settings timer only to catch a killed server
        # (no final file event), or recover a dropped filesystem watch.
        if self.isVisible() and (
            self._rows is None or any(row["sessions"] for row in self._rows)
            or not (self._watcher.files() or self._watcher.directories())
        ):
            self.refresh()

    @Slot()
    def refresh(self):
        if not self.isVisible():
            return
        if self._busy:
            self._pending = True
            return
        path = history_path()
        target = str(path if path.is_file() else path.parent)
        watched = self._watcher.files() + self._watcher.directories()
        if target not in watched:
            if watched:
                self._watcher.removePaths(watched)
            self._watcher.addPath(target)
        self._busy = True

        def read():
            try:
                rows = snapshot()
            except (OSError, ValueError, TypeError, AttributeError, RecursionError):
                rows = None
            try:
                self._ready.emit(rows)
            except RuntimeError:
                pass  # Settings closed while the file was being read.

        threading.Thread(target=read, daemon=True, name="osia-mobile-history").start()

    @Slot(object)
    def _apply(self, rows):
        self._busy = False
        if self._pending:
            self._pending = False
            if self.isVisible():
                self.refresh()
                return
        if rows != self._rows:
            self._rows = rows
            self.retranslate()

    def _show_more(self):
        self._limit += self._PAGE
        self.retranslate()

    def retranslate(self):
        self.title.setText(i18n.t("history.title"))
        self.more.setText(i18n.t("history.more"))
        rows = self._rows or []
        self.more.setVisible(len(rows) > self._limit)
        self.message.setText(i18n.t("history.unavailable" if self._rows is None else
                                    "history.local" if rows else "history.empty"))
        while self._cards.count():
            card = self._cards.takeAt(0).widget()
            card.hide()
            card.deleteLater()
        if not rows:
            return
        clock = timefmt.use_12h()

        def stamp(timestamp):
            date = datetime.fromtimestamp(timestamp)
            return f"{date:%Y-%m-%d} · {timefmt.format_hm(date.hour, date.minute, clock_12h=clock)}"

        for item in rows[:self._limit]:
            card = QFrame(self)
            card.setObjectName("providerCard")
            body = QVBoxLayout(card)
            body.setContentsMargins(12, 10, 12, 10)
            body.setSpacing(5)
            platform = {"android": "Android", "ios": "iOS"}.get(item["platform"], "")
            name = " · ".join(filter(None, (item["model"], platform)))
            body.addWidget(_label(name or i18n.t("history.unknown"), "providerName"))
            status = QHBoxLayout()
            active = item["sessions"]
            dot = QLabel()
            dot.setObjectName("statusDot")
            dot.setFixedSize(10, 10)
            dot.setProperty("state", "running" if active else "stopped")
            status.addWidget(dot)
            status.addWidget(_label(i18n.t("history.online" if active else "history.offline"), "startupLabel"), 1)
            body.addLayout(status)
            for since, via in active:
                parts = (i18n.t("history." + via) if via else "", i18n.t("history.since", date=stamp(since)))
                body.addWidget(_label(" · ".join(filter(None, parts)), "providerSub"))
            for key in ("first", "last"):
                if not active or key == "first" and item["first"] < item["last"]:
                    body.addWidget(_label(i18n.t("history." + key, date=stamp(item[key])), "providerSub"))
            self._cards.addWidget(card)
        self.updateGeometry()
