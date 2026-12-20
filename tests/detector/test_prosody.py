import sys

import pytest

from ingest.prosody import ProsodyUnavailable, analyze_verse


def test_real_verse_meter_without_rhyme():
    result = analyze_verse(
        "Ночь опустилась над рекой.\nХолодный ветер гонит пыль.\n"
        "Какая тишина вокруг!\nЯ вспоминаю это время."
    )
    assert result.meter == "ямб"
    assert result.meter_regularity == pytest.approx(1.0)
    assert result.rhyme_ratio == pytest.approx(0.0)


def test_real_prose_does_not_have_regular_meter():
    result = analyze_verse("Я жду автобус.\nОн снова опаздывает.\nПора идти домой.")
    assert result.meter is None
    assert result.meter_regularity == 0.0


def test_real_rhyme_is_detected_but_repeated_word_is_not_rhyme():
    assert analyze_verse("Свет ложится на порог,\nВетер листья поволок.").rhyme_ratio == 1.0
    repeated = analyze_verse("Там стоял большой дом\nЯ видел старый дом\nМне улыбалась река")
    assert repeated.rhyme_ratio == 0.0


def test_missing_library_reports_actionable_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "ruts", None)
    with pytest.raises(ProsodyUnavailable, match="ruTS"):
        analyze_verse("Уникальный текст для проверки ошибки импорта.\nЕще одна строка.")


def test_missing_dictionary_reports_actionable_error(monkeypatch):
    def missing_dictionary(*args, **kwargs):
        raise FileNotFoundError("dictionary missing")

    monkeypatch.setattr("ruts.VerseStats", missing_dictionary)
    with pytest.raises(ProsodyUnavailable, match="StressDict"):
        analyze_verse("Уникальный текст для проверки словаря.\nЕще одна строка.")


def test_short_candidate_is_cached():
    text = "Свет зажёгся над водою,\nЯ останусь здесь с тобою."
    assert analyze_verse(text) is analyze_verse(text)
