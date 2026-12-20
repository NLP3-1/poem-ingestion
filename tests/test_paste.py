import json
from pathlib import Path

import pytest

from ingest.demo_detector import find_poems as demo_find_poems
from ingest.detector import find_poems
from ingest.models import InputKind, Poem, PoemMetadata, SourceFormat, Status
from ingest.paste import classify_input, submit_poem


_SAMPLES = Path(__file__).resolve().parents[1] / "samples" / "paste"
_CASES = json.loads((_SAMPLES / "cases.json").read_text(encoding="utf-8"))
_MODES = json.loads((_SAMPLES / "modes.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("detector", [demo_find_poems, find_poems], ids=["demo", "k2"])
@pytest.mark.parametrize("case", _CASES, ids=[case["id"] for case in _CASES])
def test_paste_examples(case, detector):
    result = submit_poem(case["text"], detector)
    if case["expected"] == "ok":
        assert result.status == Status.OK
        assert len(result.poems) == 1
        assert result.prompt is None
    else:
        assert result.status == Status.NEEDS_INPUT
        assert result.prompt.code == case["expected"]
        assert result.prompt.text
        assert result.original_text == case["text"]
        assert not result.poems


@pytest.mark.parametrize("case", _MODES)
def test_shared_k7_examples(case):
    assert classify_input(case["text"]) == InputKind(case["mode"])


@pytest.mark.parametrize(("text", "kind"), [
    ("  «Санкт-Петербург!» ", InputKind.WORD),
    ("весна́", InputKind.WORD),
    ("ёлка, иголка, полка", InputKind.RHYME),
    ("кто-то / что-то", InputKind.RHYME),
    ("ночь - дочь", InputKind.RHYME),
    ("ночь–дочь", InputKind.UNKNOWN),
    ("два слова — фраза", InputKind.UNKNOWN),
    ("ёж\r\nлес", InputKind.POEM),
    (" \t\n", InputKind.UNKNOWN),
    ("небо / ", InputKind.UNKNOWN),
])
def test_mode_hints(text, kind):
    assert classify_input(text) == kind


def test_normalized_lines_and_original_coordinates_reach_detector():
    raw = "\ufeff\r\nВечер\r\n\r\nТихо вечер догорает, \t\r\n\tСвет ложится на порог.\r \t\r  Ветер веет,\nСад темнеет.\n"
    calls = []

    def detector(doc):
        calls.append(doc)
        return find_poems(doc)

    result = submit_poem(raw, detector)
    doc, = calls
    assert doc.format == SourceFormat.RAW_TEXT
    assert [line.source.start_line for line in doc.lines] == list(range(1, 9))
    assert [line.source.end_line for line in doc.lines if line.is_blank] == [1, 3, 6]
    assert doc.lines[3].text == "Тихо вечер догорает,"
    assert doc.lines[4].text == "\tСвет ложится на порог."
    assert doc.lines[4].indent == "\t"
    assert doc.lines[6].indent == "  "
    poem, = result.poems
    assert poem.title == "Вечер"
    assert poem.stanzas == [doc.lines[3:5], doc.lines[6:8]]
    assert (poem.source.start_line, poem.source.end_line) == (4, 8)


def test_empty_input_skips_detector():
    result = submit_poem("\r\n \t", lambda _: pytest.fail("Пустой ввод не передают в K2"))
    assert result.prompt.code == "empty_poem"


def test_detector_has_priority_and_user_fields_override_only_supplied_metadata():
    def detector(doc):
        line, = doc.lines
        return [Poem(line.source, [[line]], title="Из текста", author="Автор", year=1990)]

    info = PoemMetadata(title="Мой заголовок", translator="Переводчик", year=2020)
    result = submit_poem("Свет", detector, info)
    poem, = result.poems
    assert (poem.title, poem.author, poem.translator, poem.year) == ("Мой заголовок", "Автор", "Переводчик", 2020)
    assert result.recommended_mode is None
