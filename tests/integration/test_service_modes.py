from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from ingest import IngestService
from ingest.models import InputKind, RhymeInput, Status, WordInput


SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def test_default_handlers_share_one_service(tmp_path):
    known_words = {"москва"}
    service = IngestService(lookup_word=known_words.__contains__)
    fb2 = SAMPLES / "fb2" / "tagged" / "mixed.fb2"
    zipped_fb2 = tmp_path / "mixed.fb2.zip"
    with ZipFile(zipped_fb2, "w", ZIP_DEFLATED) as archive:
        archive.write(fb2, "mixed.fb2")

    for path, expected_count in (
        (SAMPLES / "txt" / "three_poems.txt", 3),
        (SAMPLES / "docx" / "breaks.docx", 1),
        (fb2, 2),
        (zipped_fb2, 2),
    ):
        result = service.extract_poems_from_file(path)
        assert result.status == Status.OK, (path, result.errors)
        assert len(result.poems) == expected_count, path

    pasted = service.submit_text("Снег\nИдёт", InputKind.POEM)
    assert pasted.status == Status.OK
    poem, = pasted.poems
    assert [line.text for line in poem.stanzas[0]] == ["Снег", "Идёт"]

    rhyme = service.submit_text("кровь — любовь", InputKind.RHYME)
    assert rhyme.status == Status.OK
    assert rhyme.value == RhymeInput([WordInput("кровь", "кровь"), WordInput("любовь", "любовь")])

    word = service.submit_text("Москва", InputKind.WORD)
    assert word.status == Status.OK
    assert word.value == WordInput("Москва", "москва")
