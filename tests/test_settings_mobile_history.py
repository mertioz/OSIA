"""Application-level checks for the Mobile section and the temporary window bug."""
import time

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTimeEdit, QWidget

from osia import config, i18n, mobile_history, windows_store
from osia.gui import main_popup
from osia.gui.mobile_history import MobileHistorySection
from osia.gui.network_permissions import NetworkPermissions


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def wait_until(predicate):
    deadline = time.monotonic() + 4
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(20)
    assert predicate()


def test_constructing_scheduled_and_store_controls_never_shows_top_levels(app, monkeypatch):
    class Spy(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
                flashed.append(type(obj).__name__)
            return False

    spy = Spy()
    flashed = []
    monkeypatch.setattr(windows_store, "is_store_install", lambda: True)
    monkeypatch.setattr(main_popup._SettingsPanel, "_probe_chatgpt_account", lambda self: None)
    app.installEventFilter(spy)
    try:
        permissions = NetworkPermissions()
        assert not permissions.mobile.isWindow()
        panel = main_popup._SettingsPanel()
        panel._cron_jobs = [{"task": "fixture", "enabled": False, "schedule": "1h",
                             "run_window": {"start": "08:00", "end": "18:00"}}]
        for _ in range(3):
            panel._render_cron()
            row = panel._cron_host.itemAt(0).widget()
            fields = row.findChildren(QTimeEdit)
            assert len(fields) == 2 and all(not field.isWindow() for field in fields)
            assert all(not field.isHidden() for field in fields)
        assert not flashed
    finally:
        app.removeEventFilter(spy)
    panel.deleteLater()
    permissions.deleteLater()


def test_history_refreshes_after_atomic_updates_and_token_change(app, monkeypatch, tmp_path):
    token = tmp_path / "mobile_token.txt"
    token.write_text("test-only")
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "MOBILE_TOKEN_FILE", str(token))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    journal = mobile_history.ConnectionHistory()
    section = MobileHistorySection()
    section.setFixedWidth(330)
    section.show()
    try:
        wait_until(lambda: not section._busy)
        assert section.message.text() == i18n.t("history.empty")
        profile = {"id": "c" * 64, "platform": "android", "model": "Pixel 9a"}
        journal.connected(1, "temp", profile, "lan", 1797000000)
        wait_until(lambda: len(section._rows) == 1)
        assert section._cards.count() == 1
        journal.disconnected(1)
        wait_until(lambda: not section._rows[0]["sessions"])
        journal.connected(2, "temp2", profile, "webrtc", 1797000010)
        wait_until(lambda: section._rows[0]["sessions"] == [(1797000010, "webrtc")])
        for language in ("fr", "en", "ja", "de", "zh", "es"):
            monkeypatch.setattr(i18n, "_current_lang", language)
            section.retranslate()
            section.adjustSize()
            app.processEvents()
            texts = [label.text() for label in section.findChildren(QLabel) if label.isVisible()]
            assert "Pixel 9a · Android" in texts
            assert i18n.t("history.online") in texts
            assert any(i18n.t("history.webrtc") in text for text in texts)
            assert not any("test-only" in text or "tmp" in text for text in texts)
            assert not section.findChildren(QPushButton)[0].isVisible()
        config.regenerate_mobile_token()
        section.refresh()
        wait_until(lambda: not section._rows[0]["sessions"])
        assert section._cards.count() == 1
        assert section._rows[0]["first"] == 1797000000
    finally:
        section.close()
        section.deleteLater()
