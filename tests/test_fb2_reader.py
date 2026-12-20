from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from ingest.fb2_reader import read_fb2
from ingest.models import ArchiveLimits, SourceFormat
from ingest.ports import ReadError
from ingest.txt import read_txt


_SAMPLES = Path(__file__).resolve().parents[1] / "samples"
_BOOKS = _SAMPLES / "fb2" / "tagged"
_LIMITS = ArchiveLimits()


def test_reference_poem_matches_txt_with_markup_and_indents():
    section, = read_fb2(_BOOKS / "poem.fb2", _LIMITS)
    poem, = section.candidates
    txt = read_txt(_SAMPLES / "txt" / "poem.txt", max_upload_bytes=_LIMITS.max_upload_bytes).document
    assert poem.title == txt.lines[0].text
    assert poem.stanzas == [section.lines]
    assert [(line.text, line.indent) for line in section.lines] == [(line.text, line.indent) for line in txt.lines[2:]]
    assert section.metadata["author"] == ["Анна Лесная"]
    assert poem.author is None
    assert (poem.source.start_line, poem.source.end_line) == (1, 4)
    assert poem.source.section_id == section.section_id
    assert poem.source.format == SourceFormat.FB2


def test_collection_epigraph_citation_and_stanza_boundaries():
    first, second = read_fb2(_BOOKS / "collection.fb2", _LIMITS)
    assert [first.order, second.order] == [1, 2]
    assert first.section_id != second.section_id
    winter, = first.candidates
    spring, = second.candidates
    assert first.lines[0].hints["is_title"]
    assert (winter.title, winter.author, winter.year) == ("Зима", "Иван Зимин", 2001)
    assert (winter.source.start_line, winter.source.end_line) == (2, 3)
    assert winter.stanzas[0] == first.lines[1:3]
    assert first.lines[1].hints["date"] == "2001-02-14"
    assert (spring.title, spring.author, spring.year) == ("Весна", "Мария Летова", 2003)
    assert spring.stanzas == [second.lines[:2], second.lines[2:]]
    assert [line.source.start_line for line in second.lines] == [1, 2, 3, 4]


def test_book_and_poem_translators_are_separate():
    section, = read_fb2(_BOOKS / "translation.fb2", _LIMITS)
    poem, = section.candidates
    assert section.metadata["book-title"] == "Избранные переводы"
    assert section.metadata["translator"] == ["Лев Речной"]
    assert (poem.title, poem.author, poem.translator, poem.year) == ("Берег", "Джон Рид", "Ольга Озёрная", 1910)


def test_prose_stays_available_to_k4_without_tagged_candidates():
    section, = read_fb2(_BOOKS / "prose.fb2", _LIMITS)
    assert not section.candidates
    assert [line.source.start_line for line in section.lines if line.is_blank] == [2, 5]


def test_k4_mixed_fixture_keeps_all_three_cases():
    tagged, plain, false_positive = read_fb2(_BOOKS / "mixed.fb2", _LIMITS)
    assert tagged.candidates[0].stanzas == [tagged.lines]
    assert not plain.candidates and all(line.hints["tag"] == "p" for line in plain.lines)
    assert false_positive.candidates[0].stanzas == [false_positive.lines]
    assert false_positive.lines[0].text.startswith("До следующего поезда")


def test_fallback_keeps_poem_title_without_verse_tags(tmp_path):
    path = tmp_path / "paragraph-poem.fb2"
    path.write_text(
        "<FictionBook><body><section><poem>"
        "<title><p>Первый <emphasis>снег</emphasis></p><p>Подзаголовок</p></title>"
        "<p>Тихо падает снег</p><p>Исчезают следы</p>"
        "</poem></section></body></FictionBook>",
        encoding="utf-8",
    )
    section, = read_fb2(path, _LIMITS)
    assert not section.candidates
    assert [line.text for line in section.lines] == ["Тихо падает снег", "Исчезают следы"]
    assert section.lines[0].hints["poem_title"] == "Первый снег\nПодзаголовок"
    assert [line.hints["poem_start_line"] for line in section.lines] == [1, 1]


def test_fallback_distinguishes_stanzas_and_adjacent_poems(tmp_path):
    path = tmp_path / "stanzas.fb2"
    path.write_text(
        "<FictionBook><body><section>"
        "<poem><stanza><p>Строка первая</p><p>Строка вторая</p></stanza>"
        "<stanza><p>Строка третья</p></stanza></poem>"
        "<poem><stanza><p>Строка нового стихотворения</p></stanza></poem>"
        "</section></body></FictionBook>",
        encoding="utf-8",
    )
    section, = read_fb2(path, _LIMITS)
    assert not section.candidates
    assert [line.source.start_line for line in section.lines] == [1, 2, 3, 4]
    assert [
        (line.hints["poem_start_line"], line.hints["stanza_index"]) for line in section.lines
    ] == [(1, 1), (1, 1), (1, 2), (4, 1)]


def test_nested_sections_in_source_order_without_repeated_lines(tmp_path):
    path = tmp_path / "nested.fb2"
    path.write_text(
        "<FictionBook><body><section><p>До</p><section><p>Внутри</p></section><p>После</p>"
        "</section></body><body><section><poem><v>Без строфы</v></poem></section></body></FictionBook>",
        encoding="utf-8",
    )
    sections = list(read_fb2(path, _LIMITS))
    assert [section.order for section in sections] == [1, 2, 3, 4]
    assert len({section.section_id for section in sections}) == 4
    assert [line.text for section in sections for line in section.lines] == ["До", "Внутри", "После", "Без строфы"]
    assert not sections[-1].candidates
    assert sections[-1].lines[0].hints["in_poem"]


def test_large_image_does_not_change_poems(tmp_path):
    original = _BOOKS / "collection.fb2"
    path = tmp_path / "image.fb2"
    image = b'<binary id="photo" content-type="image/jpeg">' + b"AAAA" * 1_000_000 + b"</binary>"
    path.write_bytes(original.read_bytes().replace(b"</FictionBook>", image + b"</FictionBook>"))
    assert list(read_fb2(path, _LIMITS)) == list(read_fb2(original, _LIMITS))


def test_zip_reads_only_book_and_checks_actual_byte_boundary(tmp_path):
    path = tmp_path / "book.FB2.ZIP"
    original = _BOOKS / "collection.fb2"
    data = original.read_bytes()
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("books/first.FB2", data)
        archive.writestr("cover.png", b"A" * 10000)
    assert list(read_fb2(path, ArchiveLimits(max_unpacked_bytes=len(data)))) == list(read_fb2(original, _LIMITS))
    with pytest.raises(ReadError) as error:
        list(read_fb2(path, ArchiveLimits(max_unpacked_bytes=len(data) - 1)))
    assert error.value.diagnostic.code == "unpacked_limit_exceeded"


@pytest.mark.parametrize("names", [["info.txt"], ["first.fb2", "nested/SECOND.FB2"]])
def test_archive_requires_exactly_one_book(tmp_path, names):
    path = tmp_path / "example.fb2.zip"
    with ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, "<FictionBook/>")
    with pytest.raises(ReadError) as error:
        list(read_fb2(path, _LIMITS))
    assert error.value.diagnostic.code == "fb2_zip_member_count"


@pytest.mark.parametrize("xml", [
    b"<FictionBook><body>",
    b"<book/>",
    b"<!DOCTYPE FictionBook><FictionBook/>",
    b'<FictionBook><body><section><p>\xff</p></section></body></FictionBook>',
])
def test_invalid_xml_is_reported(tmp_path, xml):
    path = tmp_path / "broken.fb2"
    path.write_bytes(xml)
    with pytest.raises(ReadError) as error:
        list(read_fb2(path, _LIMITS))
    assert error.value.diagnostic.code == "invalid_fb2"


def test_early_section_available_before_late_error(tmp_path):
    path = tmp_path / "late-error.fb2"
    path.write_bytes(b"<FictionBook><body><section><p>First</p></section>" + b" " * 70000 + b"</broken>")
    sections = read_fb2(path, _LIMITS)
    assert next(sections).lines[0].text == "First"
    with pytest.raises(ReadError) as error:
        next(sections)
    assert error.value.diagnostic.code == "invalid_fb2"


def test_limit_stops_stream_after_first_section_even_inside_binary(tmp_path):
    path = tmp_path / "oversize.fb2.zip"
    data = b"<FictionBook><body><section><p>First</p></section></body><binary>"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("book.fb2", data + b"A" * 140000 + b"</binary></FictionBook>")
    sections = read_fb2(path, ArchiveLimits(max_unpacked_bytes=70000))
    assert next(sections).lines[0].text == "First"
    with pytest.raises(ReadError) as error:
        next(sections)
    assert error.value.diagnostic.code == "unpacked_limit_exceeded"


def test_direct_reader_rejects_bad_archive_and_oversized_upload(tmp_path):
    path = tmp_path / "broken.fb2.zip"
    path.write_bytes(b"not an archive")
    with pytest.raises(ReadError) as error:
        list(read_fb2(path, _LIMITS))
    assert error.value.diagnostic.code == "invalid_fb2"
    with pytest.raises(ReadError) as error:
        list(read_fb2(path, ArchiveLimits(max_upload_bytes=4)))
    assert error.value.diagnostic.code == "upload_limit_exceeded"
