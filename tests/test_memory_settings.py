"""Memory UI checks using real Qt widgets and a disposable PC store."""

import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QThreadPool, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from osia import config, conversations, i18n, memory
from osia.gui import main_popup as ui


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(20)
    assert predicate()


def example(i):
    return {
        "id": f"mem_item_{i:04d}", "key": f"note{i}", "type": "workflow",
        "category": "workflow", "title": f"<b>Workflow {i}</b>",
        "created_at": "2026-01-02T03:04:05Z", "updated_at": "2026-12-01T10:15:00Z",
        "value": {"kind": "steps", "data": ["Read", f"Review {i}"]},
        "device": {"origin": "pc"}, "tags": [f"project-{i}"],
    }


@pytest.fixture
def panel(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("OSIA_REDUCED_MOTION", "1")
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(conversations, "CONVERSATIONS_DIR", tmp_path / "chats")
    monkeypatch.setattr(i18n, "_current_lang", "fr")
    monkeypatch.setattr(ui, "load_api_keys", lambda: {})
    monkeypatch.setattr(ui, "get_all_models", lambda **kwargs: [])
    for method in ("_refresh_visible_probes", "_probe_chatgpt_account",
                   "_refresh_startup_status", "_refresh_mcp_status", "_refresh_gmail_rest_status"):
        monkeypatch.setattr(ui._SettingsPanel, method, lambda *args, **kwargs: None)
    monkeypatch.setattr(memory, "MEMORY_FILE", tmp_path / "memory.json")
    monkeypatch.setattr(memory, "_default_store", None)
    memory.MEMORY_FILE.write_text(json.dumps({
        "schema_version": 1, "updated_at": "2026-12-01T10:15:00Z",
        "entries": [example(i) for i in range(125)],
    }), encoding="utf-8")
    widget = ui._SettingsPanel()
    widget.resize(600, 490)
    widget.show()
    QTest.qWait(100)
    try:
        yield widget
    finally:
        widget.hide()
        QThreadPool.globalInstance().waitForDone(3000)
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


def test_memory_is_lazy_searchable_and_observes_external_replacement(panel):
    assert panel._memory_entries_host.count() == 0
    assert not panel._memory_watch.files()
    panel.show_category("settings.cat.memory")
    wait_for(lambda: len(panel._memory_entries) == 125)
    assert panel._memory_entries_host.count() == panel._MEMORY_PAGE_SIZE
    assert panel._memory_more.isVisible()
    first = panel._memory_entries_host.itemAt(0).widget()
    panel._memory_more.click()
    assert panel._memory_entries_host.count() == 2 * panel._MEMORY_PAGE_SIZE
    assert panel._memory_entries_host.itemAt(0).widget() is first
    panel._memory_search.setText("project-124")
    assert panel._memory_entries_host.count() == 1
    assert not panel._memory_clear_btn.isEnabled()
    row = panel._memory_entries_host.itemAt(0).widget()
    title = row.findChild(QLabel, "providerName")
    assert title.text() == "<b>Workflow 124</b>" and title.textFormat() == Qt.TextFormat.PlainText
    assert "Procédure" in row.findChild(QLabel, "providerSub").text()
    assert "[" not in row.findChild(QLabel, "sectionSub").text()
    other = memory.MemoryStore()
    assert other.delete_entry("mem_item_0124")
    wait_for(lambda: len(panel._memory_entries) == 124)
    assert panel._memory_entries_host.itemAt(0).widget().text() == i18n.t("settings.memory.no_match")
    other.clear()
    wait_for(lambda: not panel._memory_entries)
    panel.show_category("settings.cat.general")
    assert not panel._memory_watch.files() and not panel._memory_watch.directories()


def test_step_data_and_device_metadata_survive_a_title_change(panel):
    store = memory.MemoryStore()
    original = store.get_entry("mem_item_0000")
    dialog = ui._MemoryEditDialog(panel, original)
    assert dialog._value_edit.toPlainText() == "Read\nReview 0"
    dialog._title_input.setText("Mon projet")
    dialog._on_save()
    updated = store.get_entry(original["id"])
    assert updated["title"] == "Mon projet"
    for field in ("value", "device", "tags", "created_at"):
        assert updated[field] == original[field]
    stale = ui._MemoryEditDialog(panel, original)
    stale._title_input.setText("Late edit")
    stale._on_save()
    assert stale._error.text() == i18n.t("settings.memory.conflict")
    assert store.get_entry(original["id"]) == updated


def test_new_entry_validation_and_localization(panel):
    dialog = ui._MemoryEditDialog(panel, {})
    assert dialog._type_combo.currentData() == "fact"
    assert dialog._kind_combo.currentData() == "text"
    assert dialog._category_combo.currentData() == "user"
    assert dialog._type_combo.currentText() == "Information"
    dialog._title_input.setText("Poste de travail")
    dialog._key_input.setText("bureau")
    dialog._on_save()
    assert dialog._error.text() == i18n.t("settings.memory.invalid")
    dialog._value_edit.setPlainText("Écran principal à droite")
    dialog._on_save()
    assert dialog.saved_entry["source"] == "explicit_user"
    assert memory.MemoryStore().get_entry(dialog.saved_entry["id"]) == dialog.saved_entry


def test_clear_confirmation_targets_the_view_the_user_saw(panel, monkeypatch):
    panel.show_category("settings.cat.memory")
    wait_for(lambda: len(panel._memory_entries) == 125)

    def accept_after_external_edit(_dialog):
        memory.MemoryStore().upsert_entry(example(125))
        return True

    monkeypatch.setattr(ui._MemoryClearDialog, "exec", accept_after_external_edit)
    panel._on_memory_clear_all()
    assert panel._memory_status.text() == i18n.t("settings.memory.conflict")
    assert len(memory.MemoryStore().list_entries()) == 126
