"""Desktop language coverage and the 14-step local onboarding flow."""

import os
from string import Formatter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from osia import i18n
from osia.gui.guide_slideshow import _SLIDES
from osia.gui.onboarding import OnboardingDialog


def _fields(text):
    return sorted(
        (key, spec, conversion or "")
        for _, key, spec, conversion in Formatter().parse(text)
        if key is not None
    )


def test_desktop_catalogue_has_all_languages_and_preserves_format_fields():
    for key, entry in i18n.TRANSLATIONS.items():
        assert set(i18n.LANGUAGES) <= entry.keys(), key
        expected = _fields(entry["en"])
        for language, text in entry.items():
            assert text.strip(), (language, key)
            assert _fields(text) == expected, (language, key)
            assert not any(c in text for c in ("Ã", "Â", "�")), (language, key)
            assert not any(128 <= ord(c) <= 159 for c in text), (language, key)


@pytest.mark.parametrize("language", i18n.LANGUAGES)
def test_guide_reflows_when_resized_after_a_long_caption(language, tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(i18n, "_current_lang", language)
    dialog = OnboardingDialog(state_path=tmp_path / "guide.json")
    try:
        dialog.show()
        for index in (6, 11, 12, 0):
            dialog._index = index
            dialog._render()
            for width, height in ((720, 480), (440, 330), (600, 390), (445, 335)):
                dialog.resize(width, height)
                app.processEvents()
                assert dialog._illustration.height() > 0
                assert dialog._illustration.geometry().bottom() < dialog._title.geometry().top()
                for label in (dialog._caption, dialog._title):
                    assert label.heightForWidth(label.width()) <= label.height()
                    assert label.geometry().right() < dialog._next.geometry().left()
                assert dialog._caption.geometry().bottom() < dialog.height()
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


@pytest.mark.parametrize("language", i18n.LANGUAGES)
def test_localized_guide_moves_in_both_directions_without_writing_settings(
    language, tmp_path, monkeypatch,
):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(i18n, "_current_lang", language)
    state = tmp_path / "guide.json"
    slides = _SLIDES[language]
    assert len(slides) == len(set(slides)) == 14
    assert all(mark in slides[6][1] for mark in ("/", "@"))
    assert "Alt+P" in slides[11][1] and "Alt+O" in slides[12][1]
    dialog = OnboardingDialog(state_path=state)
    try:
        dialog.resize(dialog.minimumSize())
        dialog.show()
        app.processEvents()
        assert dialog.findChildren(QPushButton) == [dialog._next]
        for index, (title, caption) in enumerate(slides):
            app.processEvents()
            assert dialog._title.text() == title
            assert dialog._caption.text() == caption
            assert dialog._illustration.accessibleName() == title
            assert dialog._illustration.accessibleDescription() == caption
            for label in (dialog._caption, dialog._title):
                assert label.heightForWidth(label.width()) <= label.height()
            assert dialog._illustration.height() > 0
            if index < len(slides) - 1:
                dialog._next.click()
        assert dialog._next.accessibleName() == i18n.t("guide.finish")
        QTest.keyClick(dialog, Qt.Key.Key_Left)
        assert dialog._index == 12
        assert dialog._next.accessibleName() == i18n.t("guide.next")
        assert dialog.isVisible()
        alternate = "en" if language != "en" else "fr"
        i18n.set_language(alternate, persist=False)
        assert dialog._index == 12
        assert dialog._caption.text() == _SLIDES[alternate][12][1]
        assert not state.exists()
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
    assert not state.exists()
