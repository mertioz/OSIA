"""Scheduled task presentation and control on the paired PC and phone."""

from __future__ import annotations

import os
import sys
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QTimeEdit

from osia import config, conversations, i18n, notifications, scheduled_tasks
from osia.gui import main_popup


@pytest.mark.parametrize(("window", "due", "expected"), [
    (None, "2026-12-13T23:15", "2026-12-13T23:15"),
    (("08:00", "12:00"), "2026-12-13T06:25", "2026-12-13T08:00"),
    (("08:00", "12:00"), "2026-12-13T08:00", "2026-12-13T08:00"),
    (("08:00", "12:00"), "2026-12-31T12:00", "2027-01-01T08:00"),
    (("22:00", "03:00"), "2026-12-13T02:59", "2026-12-13T02:59"),
    (("22:00", "03:00"), "2026-12-13T03:00", "2026-12-13T22:00"),
    (("22:00", "03:00"), "2026-12-13T23:00", "2026-12-13T23:00"),
])
def test_paired_hours_respect_the_pc_window_without_moving_the_trigger(window, due, expected):
    task = {
        "enabled": True, "schedule": "every 15 minutes", "next_run_at": due,
        "last_run_at": "2026-12-13T00:01:47", "last_status": "error",
        "last_error": "private error body", "execution_records": [{"arguments": "private"}],
    }
    if window:
        task["run_window"] = dict(zip(("start", "end"), window))
    revision = scheduled_tasks.cron_jobs_revision([task])
    summary = scheduled_tasks.task_run_summary(task)
    assert summary == {
        "last_run_at": "2026-12-13T00:01", "last_status": "failed", "next_start_at": expected,
    }
    mobile, = scheduled_tasks.sanitized_mobile_jobs([task])
    assert all(mobile[key] == value for key, value in summary.items())
    assert "private" not in str(mobile)
    assert task["next_run_at"] == due
    assert revision == scheduled_tasks.cron_jobs_revision([task])
    assert "next_start_at" not in scheduled_tasks.task_run_summary({**task, "enabled": False})


def test_uncertain_or_malformed_results_cannot_announce_success():
    job = {
        "id": "cron_test_summary", "task": "Check the status", "enabled": True,
        "schedule": "once:2026-12-13T23:15", "next_run_at": "2026-12-13T23:15",
        "last_status": "completed", "last_error": "sensitive", "last_run_at": "sensitive",
    }
    assert scheduled_tasks.task_run_summary(job)["last_status"] == "completed_unverified"
    job.update(last_status="sensitive", active_occurrence_id="sensitive info", execution_state="running")
    summary = scheduled_tasks.task_run_summary(job)
    assert summary["last_status"] == "outcome_unknown"
    assert "sensitive" not in str(summary)
    job.update(active_occurrence_id="occ-1", cancel_requested_occurrence_id="occ-1")
    assert scheduled_tasks.task_run_summary(job) == {
        "active_occurrence_id": "occ-1", "cancel_requested": True,
    }


def test_windows_notification_passes_text_as_data_only(monkeypatch):
    for package in ("winotify", "win10toast", "plyer"):
        monkeypatch.setitem(sys.modules, package, None)
    monkeypatch.setattr(notifications.shutil, "which", lambda _: "powershell.exe")
    probe = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(notifications, "run_background_probe", probe)
    title, body = "Fixture title", "Agenda de l’équipe, « réunion » & notes"
    assert notifications._notify_windows(title, body)
    args, kwargs = probe.call_args
    assert title not in str(args) and body not in str(args)
    assert kwargs["env"]["OSIA_NOTICE_TITLE"] == title
    assert kwargs["env"]["OSIA_NOTICE_BODY"] == body
    assert os.getenv("OSIA_NOTICE_BODY") != body


@pytest.mark.parametrize("language", i18n.LANGUAGES)
def test_every_task_control_and_notification_has_localized_text(monkeypatch, language):
    monkeypatch.setattr(i18n, "_current_lang", language)
    for key, translations in i18n.TRANSLATIONS.items():
        if key.startswith("cron."):
            assert translations.get(language), key
            text = i18n.t(key)
            assert not any(c in text for c in ("Ã", "Â", "�")), key
            assert not any(128 <= ord(c) <= 159 for c in text), key
    unconfirmed = notifications.scheduled_notification_text(None)
    assert notifications.scheduled_notification_text("completed") == unconfirmed
    assert notifications.scheduled_notification_text("success_verified") != unconfirmed
    assert language == i18n.get_language()


@pytest.fixture
def editor(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("OSIA_REDUCED_MOTION", "1")
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(config, "_ensure_config_dir", lambda: None)
    monkeypatch.setattr(conversations, "CONVERSATIONS_DIR", tmp_path / "conversations")
    monkeypatch.setattr(i18n, "_current_lang", "fr")
    monkeypatch.setattr(main_popup, "load_api_keys", lambda: {})
    monkeypatch.setattr(main_popup, "get_all_models", lambda **_: [])
    for method in ("_refresh_visible_probes", "_probe_chatgpt_account",
                   "_refresh_startup_status", "_refresh_mcp_status", "_refresh_gmail_rest_status"):
        monkeypatch.setattr(main_popup._SettingsPanel, method, lambda *args, **kwargs: None)
    saved = scheduled_tasks.replace_scheduled_tasks_from_settings([{
        "task": "Inspect the calendar", "title": "Agenda",
        "schedule": "every 3 days at 20:00", "enabled": True,
        "model": {"id": "same", "provider": "chatgpt_account", "label": "My account"},
        "run_window": {"start": "08:00", "end": "11:00"},
    }])
    assert saved["ok"]
    panel = main_popup._SettingsPanel()
    panel.resize(560, 480)
    panel.show()
    panel.show_category("settings.cat.advanced")
    QTest.qWait(120)
    try:
        yield panel
    finally:
        panel.hide()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


def test_pc_editor_preserves_the_provider_and_can_clear_a_pin(editor, monkeypatch):
    from osia.agent import MODEL

    assert scheduled_tasks.scheduled_model_selection(None) == (MODEL, "ollama")
    config.set_model_selection("same", "chatgpt_account")
    assert scheduled_tasks.scheduled_model_selection(None) == ("same", "chatgpt_account")
    assert scheduled_tasks.scheduled_model_selection(
        {"id": "same", "provider": "openai"}
    ) == ("same", "openai")
    assert editor._cron_current_model_metadata()["provider"] == "chatgpt_account"
    choices = Mock(return_value=[{"provider": "openai", "id": "same", "label": "API"}])
    monkeypatch.setattr(main_popup, "get_all_models", choices)
    monkeypatch.setattr(main_popup, "configured_api_providers", lambda _: {"openai"})
    editor._chatgpt_last_status = {
        "available": True, "connected": True,
        "models": [{"id": "same", "label": "Account"}],
    }
    editor._refresh_cron_models()
    combo = editor._cron_model_combos[0]
    assert combo.currentData()["provider"] == "chatgpt_account"
    assert {combo.itemData(index)["provider"] for index in range(1, combo.count())} == {
        "openai", "chatgpt_account",
    }
    combo.setCurrentIndex(0)
    assert "model" not in config.get_setting("cron_jobs")[0]
    assert choices.call_count == 1


def test_pc_schedule_updates_do_not_erase_a_draft_or_stop_a_later_run(editor):
    row = editor._cron_host.itemAt(0).widget()
    assert len(row.findChildren(QTimeEdit)) == 2
    assert editor._compose_cron_schedule("days_at", "3 à 20:00") == "every 3 days at 20:00"
    assert editor._compose_cron_schedule("days_at", "3 @ 8:00 PM") == "every 3 days at 20:00"
    instruction = row.findChild(QLineEdit, "keyInput")
    instruction.setText("Unsaved work")
    jobs = config.get_setting("cron_jobs")
    jobs[0].update(execution_state="running", active_occurrence_id="first")
    config.set_setting("cron_jobs", jobs)
    editor._refresh_cron_snapshot()
    assert instruction.text() == "Unsaved work"
    status, _, stop = editor._cron_status_rows[0]
    assert status.text() == "En cours"
    assert stop.isVisible()
    stop.pressed.emit()
    jobs[0]["active_occurrence_id"] = "second"
    config.set_setting("cron_jobs", jobs)
    editor._refresh_cron_snapshot()
    stop.clicked.emit()
    assert "cancel_requested_occurrence_id" not in config.get_setting("cron_jobs")[0]
    QTest.mouseClick(stop, Qt.MouseButton.LeftButton)
    stored = config.get_setting("cron_jobs")[0]
    assert stored["cancel_requested_occurrence_id"] == "second"
    assert stored["enabled"]
    assert status.text() == "Arrêt en cours…"
    assert not stop.isEnabled()


def test_invalid_time_does_not_replace_an_existing_schedule(editor):
    before = config.get_setting("cron_jobs")
    editor._on_cron_field(0, "schedule", "at 25:99")
    assert config.get_setting("cron_jobs") == before
    assert editor._cron_error.text() == i18n.t("cron.invalid")
    editor._on_cron_field(0, "schedule", "at 08:15")
    assert config.get_setting("cron_jobs")[0]["schedule"] == "at 08:15"
    assert not editor._cron_error.isVisible()


def test_visible_editor_follows_atomic_pc_replacements_without_rebuilding_fields(editor):
    row = editor._cron_host.itemAt(0).widget()
    status, _, _ = editor._cron_status_rows[0]
    assert editor._cron_watch.files()
    for outcome in ("success_verified", "outcome_unknown"):
        jobs = config.get_setting("cron_jobs")
        jobs[0].update(last_status=outcome, last_run_at="2026-12-13T21:15")
        config.set_setting("cron_jobs", jobs)
        expected = f"{i18n.t('cron.' + outcome)} · 13/12/2026 21:15"
        for _ in range(40):
            QTest.qWait(25)
            if status.text() == expected:
                break
        assert status.text() == expected
        assert editor._cron_host.itemAt(0).widget() is row
    editor.show_category("settings.cat.general")
    assert not editor._cron_watch.files()
    assert not editor._cron_refresh.isActive()
