from pathlib import Path

import pytest

from ingest import IngestService, extract_poems_from_file
from ingest.models import ArchiveLimits, SourceFormat, SourceRef, Status
from ingest.txt import read_txt


SAMPLES = Path(__file__).resolve().parents[1] / "samples" / "txt"
EXPECTED_LINES = [
    "Тихо вечер догорает,",
    "    Свет ложится на порог.",
    "Ветер листья поднимает,",
    "    Сад укрылся между строк.",
]


def test_canonical_txt_keeps_title_coordinates_and_stanza():
    result = extract_poems_from_file(SAMPLES / "poem.txt")

    assert result.status == Status.OK
    assert not result.errors
    (poem,) = result.poems
    assert poem.title == "Вечер у реки"
    assert poem.source == SourceRef(SourceFormat.TXT, "main", 3, 6)
    assert poem.author is poem.translator is poem.year is None
    (stanza,) = poem.stanzas
    assert [line.text for line in stanza] == EXPECTED_LINES
    assert [line.source.start_line for line in stanza] == [3, 4, 5, 6]
    assert [line.indent for line in stanza] == ["", "    ", "", "    "]


def test_three_poems_among_prose_in_source_order():
    result = extract_poems_from_file(SAMPLES / "three_poems.txt")

    assert result.status == Status.OK
    assert [poem.title for poem in result.poems] == ["Вечер у реки", "Сад в мае", "Дорога"]
    assert [(p.source.start_line, p.source.end_line) for p in result.poems] == [(5, 8), (14, 17), (23, 31)]
    assert [[line.source.start_line for line in stanza] for stanza in result.poems[-1].stanzas] == [
        [23, 24, 25, 26], [28, 29, 30, 31],
    ]


def test_prose_is_an_empty_success_and_is_logged():
    events = []
    result = IngestService(record_event=events.append).extract_poems_from_file(SAMPLES / "prose.txt")

    assert result.status == Status.OK
    assert result.poems == result.errors == result.warnings == []
    started, finished = events
    assert [event.phase for event in events] == ["started", "finished"]
    assert started.request_id == finished.request_id
    assert started.kind == finished.kind == "file"
    assert started.filename == "prose.txt"
    assert finished.status == Status.OK
    assert finished.poem_count == 0


def test_indented_prose_does_not_produce_a_poem(tmp_path):
    path = tmp_path / "prose.txt"
    path.write_text(
        "После работы он заехал в магазин.\n    По дороге домой начался дождь.\n"
        "У подъезда он раскрыл зонт.\n    Ливень закончился к вечеру.\n",
        encoding="utf-8",
    )

    result = extract_poems_from_file(path)

    assert result.status == Status.OK
    assert result.poems == []


@pytest.mark.parametrize("filename", ["utf8_bom.txt", "crlf.txt"])
def test_bom_and_crlf_preserve_text_and_source_numbers(filename):
    path = SAMPLES / filename
    data = path.read_bytes()
    if filename == "utf8_bom.txt":
        assert data.startswith(b"\xef\xbb\xbf")
    else:
        assert data.count(b"\r\n") == data.count(b"\n") == 6
    document = read_txt(path).document
    assert document is not None
    assert [line.text for line in document.lines] == ["Вечер у реки", "", *EXPECTED_LINES]
    assert [line.source.start_line for line in document.lines] == list(range(1, 7))
    assert document.lines[1].is_blank

    result = extract_poems_from_file(path)
    assert result.status == Status.OK
    assert result.poems[0].source.start_line == 3
    assert result.poems[0].source.end_line == 6


def test_detector_receives_tabs_spaces_empty_line_and_original_order():
    documents = []

    def detector(document):
        documents.append(document)
        return []

    path = SAMPLES / "indent.txt"
    result = IngestService(detector=detector).extract_poems_from_file(path)
    assert result.status == Status.OK
    (document,) = documents
    assert document.source_id == str(path)
    assert document.format == SourceFormat.TXT
    assert [(line.text, line.indent, line.is_blank) for line in document.lines] == [
        ("Лесенка", "", False),
        ("", "", True),
        ("\tСнова", "\t", False),
        ("  \tслышу  ", "  \t", False),
        ("\t\tтихий плеск,", "\t\t", False),
        (" \t ", " \t ", True),
        ("  И река звенит вдали.", "  ", False),
    ]
    assert [line.source for line in document.lines] == [
        SourceRef(SourceFormat.TXT, "main", index, index) for index in range(1, 8)
    ]


@pytest.mark.parametrize(
    ("filename", "code", "hint"),
    [("empty.txt", "empty_file", "Файл пуст"),
     ("binary.txt", "binary_file", "UTF-8"),
     ("too_large.txt", "upload_limit_exceeded", "64 байт")],
)
def test_invalid_txt_has_helpful_error_and_never_calls_detector(filename, code, hint):
    events = []

    def detector(_document):
        pytest.fail("Невалидный TXT передан детектору")

    service = IngestService(limits=ArchiveLimits(max_upload_bytes=64), detector=detector, record_event=events.append)

    result = service.extract_poems_from_file(SAMPLES / filename)

    assert result.status == Status.ERROR
    assert not result.poems
    (error,) = result.errors
    assert error.code == code
    assert hint in error.text
    started, finished = events
    assert started.request_id == finished.request_id
    assert finished.status == Status.ERROR
    assert finished.errors == (error,)


@pytest.mark.parametrize(
    ("data", "code"),
    [("Зима".encode("cp1251"), "invalid_encoding"),
     ("Зима".encode("utf-16"), "invalid_encoding"),
     (b"\xef\xbb\xbf\t \r\n", "empty_file"),
     (b"%PDF-1.7\n", "binary_file"),
     (b'<?xml version="1.0"?><FictionBook><body/></FictionBook>', "format_mismatch")],
)
def test_txt_content_must_match_the_extension_and_supported_encoding(tmp_path, data, code):
    path = tmp_path / "text.TXT"
    path.write_bytes(data)

    result = extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert result.errors[0].code == code


def test_mixed_line_endings_and_real_trailing_blank_lines(tmp_path):
    path = tmp_path / "mixed.txt"
    path.write_bytes("первая\rвторая\r\nтретья\u2028всё ещё третья\n\n".encode("utf-8"))
    document = read_txt(path).document

    assert document is not None
    assert [line.text for line in document.lines] == ["первая", "вторая", "третья\u2028всё ещё третья", ""]
    assert document.lines[-1].is_blank
