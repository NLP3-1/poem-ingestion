import json
import random
from dataclasses import replace
from pathlib import Path

import pytest

from ingest import IngestService
from ingest.detector import DetectorInputError, analyze_document, find_poems
from ingest.models import Document, ExtractionResult, InputKind, Line, SourceFormat, SourceRef, Status
from ingest.txt import read_txt


CORPUS = Path(__file__).resolve().parents[2] / "samples" / "detector" / "annotations.json"
CASES = json.loads(CORPUS.read_text(encoding="utf-8"))
LINGUISTIC_CORPUS = CORPUS.parent / "linguistic" / "annotations.json"
LINGUISTIC_CASES = json.loads(LINGUISTIC_CORPUS.read_text(encoding="utf-8"))


def make_lines(texts, *, format=SourceFormat.RAW_TEXT, section="main", hints=None):
    return [Line(SourceRef(format, section, i, i), text,
                 text[:len(text) - len(text.lstrip(" \t"))], not text.strip(),
                 (hints or {}).get(i, {})) for i, text in enumerate(texts, 1)]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["file"])
def test_annotated_corpus_preserves_titles_stanzas_and_boundaries(case):
    document = read_txt(CORPUS.parent / case["file"]).document
    assert document is not None
    snapshot = document.lines.copy()
    poems = find_poems(document)

    assert len(poems) == len(case["poems"])
    for poem, expected in zip(poems, case["poems"], strict=True):
        assert poem.source == SourceRef(SourceFormat.TXT, expected["section_id"],
                                       expected["start_line"], expected["end_line"])
        assert poem.title == expected["title"]
        assert [[line.source.start_line for line in stanza] for stanza in poem.stanzas] == expected["stanzas"]
        for stanza in poem.stanzas:
            for line in stanza:
                assert line is document.lines[line.source.start_line - 1]
    assert document.lines == snapshot


@pytest.mark.parametrize("case", LINGUISTIC_CASES, ids=lambda case: case["file"])
def test_linguistic_corpus_preserves_gold_annotations(case):
    document = read_txt(LINGUISTIC_CORPUS.parent / case["file"]).document
    assert document is not None
    snapshot = document.lines.copy()
    poems = find_poems(document)
    assert len(poems) == len(case["poems"])
    for poem, expected in zip(poems, case["poems"], strict=True):
        assert poem.source == SourceRef(SourceFormat.TXT, expected["section_id"],
                                       expected["start_line"], expected["end_line"])
        assert poem.title == expected["title"]
        assert [[line.source.start_line for line in stanza] for stanza in poem.stanzas] == expected["stanzas"]
        assert all(line is document.lines[line.source.start_line - 1]
                   for stanza in poem.stanzas for line in stanza)
    assert document.lines == snapshot


def test_multi_fragment_staircase_keeps_all_original_indents():
    document = read_txt(LINGUISTIC_CORPUS.parent / "multi_fragment_ladder.txt").document
    assert document is not None
    (poem,) = find_poems(document)
    assert poem.line_groups is not None
    assert [[ref.start_line for ref in group] for group in poem.line_groups] == [[3, 5, 7, 8]]
    for line in poem.stanzas[0]:
        assert line is document.lines[line.source.start_line - 1]


def test_diagnostics_expose_structural_list_evidence_without_changing_result():
    document = read_txt(LINGUISTIC_CORPUS.parent / "cities.txt").document
    assert document is not None
    result = analyze_document(document)
    assert result.poems == find_poems(document) == []
    (candidate,) = result.candidates
    assert candidate.features["isolated_word_ratio"] >= 0.75
    assert candidate.features["is_enumeration"] == 1
    assert candidate.reason == "enumeration"
    assert candidate.decision == "prose"


def test_white_verse_with_complete_sentences_has_meter_evidence():
    document = read_txt(LINGUISTIC_CORPUS.parent / "sentence_verse.txt").document
    assert document is not None
    result = analyze_document(document)
    (candidate,) = result.candidates
    assert candidate.features["meter_regularity"] > 0.9
    assert candidate.features["has_meter"] == 1
    assert candidate.reason == "regular_meter"
    assert candidate.decision == "verse"
    assert result.poems == find_poems(document)


def test_staircase_groups_do_not_replace_or_reorder_source_lines():
    document = read_txt(CORPUS.parent / "staircase.txt").document
    assert document is not None
    (poem,) = find_poems(document)
    assert poem.line_groups is not None
    assert [[ref.start_line for ref in group] for group in poem.line_groups] == [[3, 4, 5, 7], [9, 10, 11]]
    assert [line.indent for line in poem.stanzas[0]] == ["", "    ", "        ", "            "]
    assert [ref for group in poem.line_groups for ref in group] == [line.source for stanza in poem.stanzas for line in stanza]


def test_sections_never_join_even_with_matching_text_and_line_numbers():
    texts = ["Снег ложится на ладони,", "Гаснет дальний свет в вагоне."]
    left = make_lines(texts, format=SourceFormat.DOCX, section="table1:column1")
    right = make_lines(texts, format=SourceFormat.DOCX, section="table1:column2")
    poems = find_poems(Document("test", SourceFormat.DOCX, left + right))
    assert len(poems) == 2
    assert [p.source.section_id for p in poems] == ["table1:column1", "table1:column2"]
    assert [p.stanzas for p in poems] == [[left], [right]]


@pytest.mark.parametrize("format, title_hint, verse_hint", [
    (SourceFormat.DOCX, {"style": "Heading 1"}, {"style": "Poetry"}),
    (SourceFormat.FB2, {"tag": "title"}, {"tag": "v"}),
])
def test_explicit_format_hints_support_title_without_blank_line(format, title_hint, verse_hint):
    lines = make_lines(["название без заглавной буквы", "Солнце скрывается в тучах,", "И за окном темнеет."],
                       format=format, hints={1: title_hint, 2: verse_hint, 3: verse_hint})
    (poem,) = find_poems(Document("test", format, lines))
    assert poem.title == lines[0].text
    assert poem.source == SourceRef(format, "main", 2, 3)
    assert poem.stanzas == [lines[1:]]


def test_fb2_poem_tag_is_not_automatic_confirmation_of_prose():
    lines = make_lines(["Утром он купил хлеб.", "Потом он пошёл домой.", "На улице был дождь."],
                       format=SourceFormat.FB2, hints={i: {"tag": "poem"} for i in range(1, 4)})
    assert find_poems(Document("test", SourceFormat.FB2, lines)) == []


def test_raw_text_couplet_and_tabs():
    lines = make_lines(["Свет зажёгся над водою,", "\tЯ останусь здесь с тобою."])
    (poem,) = find_poems(Document("test", SourceFormat.RAW_TEXT, lines))
    assert poem.stanzas == [lines]
    assert poem.stanzas[0][1].indent == "\t"


def test_empty_document_and_blank_lines():
    for lines in ([], make_lines(["", " \t "])):
        assert find_poems(Document("test", SourceFormat.RAW_TEXT, lines)) == []


def test_two_blank_lines_separate_untitled_poems():
    couplet = ["Свет ложится на порог,", "Ветер листья поволок."]
    lines = make_lines(couplet + ["", ""] + couplet)
    poems = find_poems(Document("test", SourceFormat.RAW_TEXT, lines))
    assert [(p.source.start_line, p.source.end_line) for p in poems] == [(1, 2), (5, 6)]


def test_diagnostics_are_internal_and_consistent():
    document = read_txt(CORPUS.parent / "staircase.txt").document
    assert document is not None
    report = analyze_document(document)
    assert report.poems == find_poems(document)
    assert {candidate.decision for candidate in report.candidates} >= {"title", "verse", "staircase_continuation"}
    assert len(report.confidence) == len(report.poems)
    assert all(0 <= candidate.score <= 1 for candidate in report.candidates)
    assert all(0 <= item.score <= 1 for item in report.confidence)
    assert report.confidence[0].source == report.poems[0].source


def test_real_detector_is_passed_to_future_paste_handler():
    text = "Свет зажёгся над водою,\nЯ останусь здесь с тобою."

    def paste(raw_text, detector, _metadata):
        assert detector is find_poems
        document = Document("paste", SourceFormat.RAW_TEXT, make_lines(raw_text.splitlines()))
        return ExtractionResult(Status.OK, detector(document))

    result = IngestService(submit_poem=paste).submit_text(text, InputKind.POEM)
    assert result.status == Status.OK
    assert len(result.poems) == 1
    assert [line.text for line in result.poems[0].stanzas[0]] == text.splitlines()


_VALID_LINE = Line(SourceRef(SourceFormat.RAW_TEXT, "main", 1, 1), "Строка")
_VALID_DOCUMENT = Document("test", SourceFormat.RAW_TEXT, [_VALID_LINE])


@pytest.mark.parametrize("document, message", [
    (None, "ожидает объект Document"),
    (replace(_VALID_DOCUMENT, format="pdf"), "Document.format"),
    (replace(_VALID_DOCUMENT, lines=None), "Document.lines"),
    (replace(_VALID_DOCUMENT, lines="text"), "Document.lines"),
    (replace(_VALID_DOCUMENT, lines=["text"]), "объект Line"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, source=None)]), "объект SourceRef"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, source=replace(_VALID_LINE.source, format=SourceFormat.TXT))]), "source.format"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, source=replace(_VALID_LINE.source, section_id=""))]), "section_id"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, source=replace(_VALID_LINE.source, start_line=0))]), "целые границы"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, source=replace(_VALID_LINE.source, start_line=2))]), "целые границы"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, source=replace(_VALID_LINE.source, start_line=True))]), "целые границы"),
    (replace(_VALID_DOCUMENT, lines=[_VALID_LINE, _VALID_LINE]), "координаты пересекаются"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, text=None)]), ".text:"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, text="первая\nвторая")]), ".text:"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, indent=4)]), ".indent:"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, is_blank=1)]), "ожидается bool"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, is_blank=True)]), "непустая строка"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, hints=None)]), ".hints:"),
    (replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, hints={"style": {"name": "x"}})]), ".hints:"),
], ids=["not-document", "format", "missing-lines", "string-lines", "not-line", "no-source",
        "format-mismatch", "section", "zero", "reversed", "bool-coordinate", "duplicate", "non-text",
        "multiline", "indent", "blank-type", "blank-conflict", "no-hints", "nested-hints"])
@pytest.mark.parametrize("detector", [find_poems, analyze_document])
def test_invalid_document_raises_clear_exception(document, message, detector):
    with pytest.raises(DetectorInputError, match=message):
        detector(document)


def test_missing_source_coordinates_do_not_join_two_poems_or_title():
    lines = make_lines(["Свет ложится на порог,", "Ветер листья поволок.", "",
                        "Ветер поднимает листья,", "Свет упал на край окна."])
    lines[3:] = [replace(line, source=replace(line.source, start_line=index, end_line=index))
                 for index, line in enumerate(lines[3:], 100)]
    poems = find_poems(Document("gap", SourceFormat.RAW_TEXT, lines))
    assert [(p.source.start_line, p.source.end_line) for p in poems] == [(1, 2), (100, 101)]

    lines = make_lines(["Новый заголовок", "Свет ложится на порог,", "Ветер листья поволок."],
                       hints={1: {"is_title": True}})
    lines[1:] = [replace(line, source=replace(line.source, start_line=index, end_line=index))
                 for index, line in enumerate(lines[1:], 10)]
    (poem,) = find_poems(Document("gap-title", SourceFormat.RAW_TEXT, lines))
    assert poem.title is None
    assert poem.source.start_line == 10


def test_coordinates_cannot_go_backwards_when_a_section_reappears():
    lines = [_VALID_LINE, replace(_VALID_LINE, source=replace(_VALID_LINE.source, section_id="other")), _VALID_LINE]
    with pytest.raises(DetectorInputError, match="порядок строк"):
        find_poems(Document("test", SourceFormat.RAW_TEXT, lines))


def test_title_is_preserved_before_isolated_staircase_fragment():
    lines = make_lines(["Лесенка", "", "    Вдруг", "", "        стихает ветер,", "            и наступает ночь"])
    (poem,) = find_poems(Document("test", SourceFormat.RAW_TEXT, lines))
    assert poem.title == "Лесенка"
    assert poem.stanzas == [[lines[2], lines[4], lines[5]]]
    assert (poem.source.start_line, poem.source.end_line) == (3, 6)


def test_fb2_namespace_tags_are_recognized():
    namespace = "{http://www.gribuser.ru/xml/fictionbook/2.0}"
    lines = make_lines(["название", "Свет ложится на порог,", "Ветер листья поволок."], format=SourceFormat.FB2,
                       hints={1: {"tag": namespace + "title"}, 2: {"tag": namespace + "v"}, 3: {"tag": "fb2:v"}})
    (poem,) = find_poems(Document("test", SourceFormat.FB2, lines))
    assert poem.title == "название"
    assert poem.stanzas == [lines[1:]]


def test_repeated_identical_words_do_not_inflate_ending_similarity():
    lines = make_lines(["Там стоял большой дом", "Я видел старый дом", "Мне улыбалась река"])
    (candidate,) = analyze_document(Document("test", SourceFormat.RAW_TEXT, lines)).candidates
    assert candidate.features["ending_similarity"] == 0


def test_service_logs_invalid_adapter_document_and_returns_safe_error(caplog):
    def broken_paste(_text, detector, _metadata):
        detector(replace(_VALID_DOCUMENT, lines=[replace(_VALID_LINE, source=None)]))
        pytest.fail("Expected DetectorInputError")

    result = IngestService(submit_poem=broken_paste).submit_text("text", InputKind.POEM)
    assert result.status == Status.ERROR
    assert result.errors[0].code == "processing_failed"
    assert "Повторите запрос" in result.errors[0].text
    assert "DetectorInputError" in caplog.text
    assert "ожидается объект SourceRef" in caplog.text


def test_deterministic_random_documents_preserve_result_invariants():
    rng = random.Random(31)
    samples = ["", " \t", "Ёжик идёт домой,", "  снег", "\t\tтихо", "— Что?", "2. Задача", "☃️", "café", "月の光", "..."]
    for _ in range(250):
        lines = make_lines([rng.choice(samples) for _ in range(rng.randrange(50))])
        document = Document("fuzz", SourceFormat.RAW_TEXT, lines)
        report = analyze_document(document)
        assert report.poems == find_poems(document)
        assert len(report.poems) == len(report.confidence)
        end = 0
        for poem in report.poems:
            flattened = [line for stanza in poem.stanzas for line in stanza]
            indices = [line.source.start_line for line in flattened]
            assert indices == sorted(set(indices))
            assert end < indices[0] == poem.source.start_line
            assert indices[-1] == poem.source.end_line
            assert all(line is lines[line.source.start_line - 1] and not line.is_blank for line in flattened)
            if poem.line_groups is not None:
                assert [ref for group in poem.line_groups for ref in group] == [line.source for line in flattened]
            end = poem.source.end_line
