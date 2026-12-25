from pathlib import Path

import pytest

from ingest import extract_poems_from_file
from ingest.models import Status
from scripts.make_docx_samples import VERSE


SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "docx"


@pytest.mark.parametrize("filename", ["breaks.docx", "paragraphs.docx", "title.docx"])
def test_docx_preserves_stanzas(filename):
    result = extract_poems_from_file(SAMPLES / filename)
    assert result.status == Status.OK
    assert not result.warnings
    (poem,) = result.poems
    assert [[line.text for line in stanza] for stanza in poem.stanzas] == [VERSE[:4], VERSE[5:]]
    if filename != "paragraphs.docx":
        assert poem.title == "Дорога"
    assert poem.author is None
    assert poem.year is None


def test_docx_columns_do_not_mix():
    result = extract_poems_from_file(SAMPLES / "columns.docx")
    assert result.status == Status.OK
    assert [p.source.section_id for p in result.poems] == ["table1:column1", "table1:column2"]
    for poem in result.poems:
        assert len(poem.stanzas[0]) == 4
        assert all(line.source.section_id == poem.source.section_id for stanza in poem.stanzas for line in stanza)
    assert result.poems[0].stanzas[0][0].text == "Тихо вечер догорает,"
    assert result.poems[1].stanzas[0][0].text == "Quietly the evening fades,"
    assert result.warnings[0].code == "docx_columns"


def test_docx_staircase():
    result = extract_poems_from_file(SAMPLES / "stairs.docx")
    assert result.status == Status.OK
    (poem,) = result.poems
    (stanza,) = poem.stanzas
    assert [line.indent for line in stanza] == ["", "    ", "        "]


def test_docx_prose():
    result = extract_poems_from_file(SAMPLES / "prose.docx")
    assert result.status == Status.OK
    assert result.poems == result.warnings == result.errors == []


@pytest.mark.parametrize("name, code", [("old.doc", "legacy_doc"), ("broken.docx", "invalid_docx")])
def test_bad_files(tmp_path, name, code):
    path = tmp_path / name
    path.write_bytes(b"bad document")
    result = extract_poems_from_file(path)
    assert result.status == Status.ERROR
    assert not result.poems
    assert result.errors[0].code == code
