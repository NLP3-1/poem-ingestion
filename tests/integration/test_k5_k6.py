from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from ingest import IngestService
from ingest.fb2_reader import read_fb2
from ingest.models import ArchiveLimits, Document, ExtractionResult, InputKind, PoemMetadata, QueryResult, SourceFormat, Status
from ingest.paste import classify_input, submit_poem


_BOOKS = Path(__file__).resolve().parents[2] / "samples" / "fb2" / "tagged"


def _tagged_only(sections, _detector):
    """Подставной K4 для проверки передачи кандидатов и поздних ошибок в K1."""
    return ExtractionResult(Status.OK, poems=[poem for section in sections for poem in section.candidates])


@pytest.mark.parametrize(("filename", "count"), [("poem.fb2", 1), ("collection.fb2", 2), ("prose.fb2", 0)])
def test_service_passes_tagged_poems_to_extractor(filename, count):
    service = IngestService(read_fb2=read_fb2, extract_fb2=_tagged_only)
    result = service.extract_poems_from_file(_BOOKS / filename)
    assert result.status == Status.OK
    assert len(result.poems) == count


def test_k4_can_pass_each_section_to_detector_without_losing_coordinates(tmp_path):
    path = tmp_path / "mixed.fb2.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.write(_BOOKS / "mixed.fb2", "nested/mixed.fb2")

    def check_sections(sections, detector):
        poems = []
        for section in sections:
            document = Document("mixed", SourceFormat.FB2, section.lines, section.metadata)
            detected = detector(document)
            if detected and section.candidates:
                assert section.candidates[0].source == detected[0].source
            poems.extend(detected)
        return ExtractionResult(Status.OK, poems=poems)

    result = IngestService(read_fb2=read_fb2, extract_fb2=check_sections).extract_poems_from_file(path)
    assert result.status == Status.OK
    assert [poem.source.section_id for poem in result.poems] == ["body/1", "body/2"]


def test_fb2_xml_wrapping_keeps_one_line_per_verse_element(tmp_path):
    path = tmp_path / "wrapped.fb2"
    path.write_text(
        "<FictionBook><body><section><poem><stanza>"
        "<v>    Ветер листья\n  поднимает,</v><v>Сад укрылся между строк.</v>"
        "</stanza></poem></section></body></FictionBook>",
        encoding="utf-8",
    )

    section, = read_fb2(path, ArchiveLimits())
    assert [line.text for line in section.lines] == [
        "    Ветер листья поднимает,", "Сад укрылся между строк.",
    ]
    document = Document("wrapped", SourceFormat.FB2, section.lines, section.metadata)
    poem, = IngestService().detector(document)
    assert poem.source == section.candidates[0].source
    assert poem.stanzas == [section.lines]
    assert poem.stanzas[0][0].indent == "    "


def test_service_discards_partial_result_on_broken_xml(tmp_path):
    path = tmp_path / "broken.fb2"
    data = (_BOOKS / "poem.fb2").read_bytes()
    path.write_bytes(data.replace(b"</FictionBook>", b" " * 70000 + b"</bad>"))
    result = IngestService(read_fb2=read_fb2, extract_fb2=_tagged_only).extract_poems_from_file(path)
    assert result.status == Status.ERROR
    assert result.errors[0].code == "invalid_fb2"
    assert not result.poems


def test_suggest_poem_then_accept_same_couplet_with_metadata():
    text = "Тихо вечер догорает,\r\n\tСвет ложится на порог."
    service = IngestService(
        submit_poem=submit_poem,
        classify_input=classify_input,
        submit_rhyme=lambda text, *, confirmed=False: QueryResult(Status.NEEDS_INPUT),
    )
    hint = service.submit_text(text, InputKind.RHYME)
    assert hint.status == Status.NEEDS_INPUT
    assert hint.original_text == text
    assert hint.recommended_mode == InputKind.POEM
    accepted = service.submit_text(hint.original_text, hint.recommended_mode, metadata=PoemMetadata(title="Вечер"))
    assert accepted.status == Status.OK
    poem, = accepted.poems
    assert poem.title == "Вечер"
    assert len(poem.stanzas[0]) == 2
    assert poem.stanzas[0][1].indent == "\t"


@pytest.mark.parametrize(("raw", "suggestion"), [("кровь — любовь", InputKind.RHYME), ("снег", InputKind.WORD)])
def test_no_automatic_mode_switch(raw, suggestion):
    result = IngestService(submit_poem=submit_poem, classify_input=classify_input).submit_text(raw, InputKind.POEM)
    assert result.status == Status.NEEDS_INPUT
    assert result.original_text == raw
    assert result.recommended_mode == suggestion
    assert result.prompt.text
