from contextlib import closing
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from ingest import IngestService
from ingest.detector import find_poems
from ingest.fb2_fallback import extract_fb2
from ingest.fb2_reader import read_fb2
from ingest.models import ArchiveLimits, SourceFormat, SourceRef, Status


_FB2 = Path(__file__).resolve().parents[2] / "samples" / "fb2"
_FALLBACK = _FB2 / "fallback"
_TAGGED = _FB2 / "tagged"


@pytest.fixture(scope="module")
def service():
    # Те же зависимости получает файловый диспетчер при сборке модуля 3.1.
    return IngestService(read_fb2=read_fb2, extract_fb2=extract_fb2, detector=find_poems)


@pytest.mark.parametrize(("filename", "expected"), [
    ("paragraphs.fb2", [("body/1", [[3, 4, 5, 6]])]),
    ("empty-lines.fb2", [("body/1", [[1, 2, 3, 4], [6, 7, 8, 9]])]),
    ("partial-tags.fb2", [("body/1", [[1, 2, 3, 4], [5, 6, 7, 8]])]),
    ("epigraph.fb2", [("body/1", [[1, 2]]), ("body/2", [[1, 2]])]),
    ("prose-in-poem.fb2", [("body/1", [[1, 2]]), ("body/1", [[5, 6, 7, 8]])]),
])
def test_k4_recovers_verse_with_original_sections_and_stanzas(service, filename, expected):
    path = _FALLBACK / filename
    result = service.extract_poems_from_file(path)
    assert result.status == Status.OK
    assert not result.warnings and not result.errors and result.prompt is None
    assert [
        (poem.source.section_id, [[line.source.start_line for line in stanza] for stanza in poem.stanzas])
        for poem in result.poems
    ] == expected

    original = {line.source: line for section in read_fb2(path, ArchiveLimits()) for line in section.lines}
    for poem, (section_id, stanzas) in zip(result.poems, expected, strict=True):
        assert poem.source == SourceRef(SourceFormat.FB2, section_id, stanzas[0][0], stanzas[-1][-1])
        # Сохраняются текст, отступы, подсказки формата и координаты K5.
        assert all(line == original[line.source] for stanza in poem.stanzas for line in stanza)


@pytest.mark.parametrize("filename", ["poem.fb2", "collection.fb2", "translation.fb2"])
def test_confirmed_tagged_poems_match_k5_without_duplicates(service, filename):
    path = _TAGGED / filename
    expected = [poem for section in read_fb2(path, ArchiveLimits()) for poem in section.candidates]
    result = service.extract_poems_from_file(path)
    assert result.status == Status.OK
    assert expected
    assert result.poems == expected
    assert not result.warnings


def test_recovered_poem_retains_metadata_available_from_k5(service):
    result = service.extract_poems_from_file(_FALLBACK / "partial-tags.fb2")
    poem, = result.poems
    assert (poem.title, poem.author, poem.year) == ("Первый снег", "Анна Лесная", 2024)


def test_same_endpoints_do_not_hide_paragraph_between_tagged_lines(service, tmp_path):
    path = tmp_path / "internal-paragraph.fb2"
    path.write_text(
        "<FictionBook><body><section><poem><stanza>"
        "<v>Тихо вечер догорает,</v><p>Свет ложится на порог.</p>"
        "<v>Ветер листья поднимает,</v><v>Сад укрылся между строк.</v>"
        "</stanza></poem></section></body></FictionBook>",
        encoding="utf-8",
    )
    section, = read_fb2(path, ArchiveLimits())
    tagged, = section.candidates
    result = service.extract_poems_from_file(path)
    poem, = result.poems
    assert poem.source == tagged.source
    assert poem.stanzas == [section.lines]


def test_poem_title_survives_when_no_v_tags_are_present(service, tmp_path):
    path = tmp_path / "no-v.fb2"
    path.write_text(
        "<FictionBook><body><section><poem><title><p>Январь</p></title>"
        "<stanza><p>Снег летит у фонаря,</p><p>Сад уснул до января.</p></stanza>"
        "</poem></section></body></FictionBook>",
        encoding="utf-8",
    )
    section, = read_fb2(path, ArchiveLimits())
    assert not section.candidates
    result = service.extract_poems_from_file(path)
    poem, = result.poems
    assert poem.title == "Январь"
    assert poem.stanzas == [section.lines]


def test_tagged_short_couplet_survives_fb2_validation(service, tmp_path):
    path = tmp_path / "short-couplet.fb2"
    path.write_text(
        "<FictionBook><body><section><poem><title><p>Зима</p></title>"
        "<stanza><v>Снег</v><v>Идёт</v></stanza></poem></section></body></FictionBook>",
        encoding="utf-8",
    )

    section, = read_fb2(path, ArchiveLimits())
    tagged, = section.candidates
    result = service.extract_poems_from_file(path)
    assert result.status == Status.OK
    assert result.poems == [tagged]


def test_recovered_line_groups_respect_fb2_stanza_boundaries(service, tmp_path):
    path = tmp_path / "staircase.fb2"
    path.write_text(
        "<FictionBook><body><section><poem>"
        "<stanza><v>Ветер веет,</v><p>    Тихо,</p></stanza>"
        "<stanza><p>        Свет ложится на порог.</p></stanza>"
        "</poem></section></body></FictionBook>",
        encoding="utf-8",
    )

    result = service.extract_poems_from_file(path)
    poem, = result.poems
    assert [[line.source.start_line for line in stanza] for stanza in poem.stanzas] == [[1, 2], [3]]
    assert [[ref.start_line for ref in group] for group in poem.line_groups] == [[1, 2], [3]]


def test_fb2_fallback_keeps_poem_metadata_without_tagged_candidate(service, tmp_path):
    path = tmp_path / "metadata-without-v.fb2"
    path.write_text(
        "<FictionBook><body><section><poem><title><p>Январь</p></title>"
        "<stanza><p>Снег летит у фонаря,</p><p>Сад уснул до января.</p></stanza>"
        "<text-author>Анна Лесная</text-author><text-author>Перевод: Лев Речной</text-author>"
        "<date value='2024-01-01'>Январь 2024</date>"
        "</poem></section></body></FictionBook>",
        encoding="utf-8",
    )

    section, = read_fb2(path, ArchiveLimits())
    assert not section.candidates
    result = service.extract_poems_from_file(path)
    poem, = result.poems
    assert (poem.title, poem.author, poem.translator, poem.year) == (
        "Январь", "Анна Лесная", "Лев Речной", 2024,
    )


def test_prose_only_returns_success_with_no_warnings(service):
    result = service.extract_poems_from_file(_TAGGED / "prose.fb2")
    assert result.status == Status.OK
    assert not result.poems and not result.warnings and not result.errors


def test_k4_works_through_file_dispatcher_for_fb2_zip(service, tmp_path):
    source = _FALLBACK / "prose-in-poem.fb2"
    path = tmp_path / "book.fb2.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.write(source, "books/book.fb2")
    result = service.extract_poems_from_file(path)
    assert result.status == Status.OK
    assert len(result.poems) == 2
    assert result == service.extract_poems_from_file(source)


def test_late_xml_failure_invalidates_earlier_poem(service, tmp_path):
    path = tmp_path / "broken.fb2"
    valid = (_TAGGED / "poem.fb2").read_bytes()
    # K5 успеет отдать первую секцию из блока чтения до повреждения XML.
    path.write_bytes(valid.replace(b"</FictionBook>", b" " * 70_000 + b"</broken>"))
    with closing(read_fb2(path, ArchiveLimits())) as sections:
        assert next(sections).candidates

    result = service.extract_poems_from_file(path)
    assert result.status == Status.ERROR
    assert not result.poems
    error, = result.errors
    assert error.code == "invalid_fb2"
    assert "Загрузите исправный FB2" in error.text
