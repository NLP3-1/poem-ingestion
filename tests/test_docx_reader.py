from zipfile import ZipFile

import pytest

from ingest import extract_poems_from_file
from ingest.docx_reader import read_docx
from ingest.models import SourceFormat, SourceRef
from scripts.make_docx_samples import VERSE, make_samples, write_docx


@pytest.fixture
def samples(tmp_path):
    make_samples(tmp_path)
    return tmp_path


@pytest.mark.parametrize("filename, offset", [("breaks.docx", 1), ("paragraphs.docx", 0), ("title.docx", 1)])
def test_lines_and_coordinates(samples, filename, offset):
    result = read_docx(samples / filename)
    assert not result.errors
    doc = result.document
    assert doc.format == SourceFormat.DOCX
    lines = doc.lines[offset:]
    assert [line.text for line in lines] == VERSE
    assert [line.source for line in lines] == [
        SourceRef(SourceFormat.DOCX, "main", n, n) for n in range(1 + offset, 10 + offset)
    ]
    assert [line.is_blank for line in lines] == [not text for text in VERSE]


def test_title_and_file_properties(samples):
    doc = read_docx(samples / "title.docx").document
    title = doc.lines[0]
    assert title.text == "Дорога"
    assert title.hints["style"] == "Title"
    assert title.hints["alignment"] == "center"
    assert title.hints["font_size_pt"] == 16
    assert doc.metadata["author"] == "Редактор"
    assert doc.metadata["created"].startswith("2026")
    assert doc.metadata["filename"] == "title.docx"


@pytest.mark.parametrize("target", ["../styles/alternate.xml", "/styles/alternate.xml"])
def test_read_docx_resolves_linked_styles_part(samples, target):
    path = samples / "linked-styles.docx"
    with ZipFile(samples / "title.docx") as original, ZipFile(path, "w") as doc:
        for part in original.namelist():
            data = original.read(part)
            if part == "[Content_Types].xml":
                data = data.replace(b"/word/styles.xml", b"/styles/alternate.xml")
            elif part == "word/_rels/document.xml.rels":
                data = data.replace(b'Target="styles.xml"', f'Target="{target}"'.encode())
            elif part == "word/styles.xml":
                part = "styles/alternate.xml"
            doc.writestr(part, data)

    title = read_docx(path).document.lines[0]
    assert title.hints["style"] == "Title"
    assert title.hints["alignment"] == "center"
    assert title.hints["font_size_pt"] == 16


def test_nested_title_style_preserves_formatting_and_title(samples):
    path = samples / "inherited-title.docx"
    with ZipFile(samples / "title.docx") as original, ZipFile(path, "w") as doc:
        for part in original.namelist():
            data = original.read(part)
            if part == "word/document.xml":
                data = data.replace(b'w:val="PoemTitle"', b'w:val="CustomTitle"')
            elif part == "word/styles.xml":
                data = data.replace(
                    b"</w:styles>",
                    b'<w:style w:type="paragraph" w:styleId="Derived">'
                    b'<w:name w:val="Derived"/><w:basedOn w:val="PoemTitle"/>'
                    b'<w:rPr><w:sz w:val="36"/></w:rPr></w:style>'
                    b'<w:style w:type="paragraph" w:styleId="CustomTitle">'
                    b'<w:name w:val="Personal"/><w:basedOn w:val="Derived"/>'
                    b'<w:pPr><w:jc w:val="left"/></w:pPr></w:style></w:styles>',
                )
            doc.writestr(part, data)

    title = read_docx(path).document.lines[0]
    assert title.hints["style"] == "Personal"
    assert title.hints["alignment"] == "left"
    assert title.hints["font_size_pt"] == 18
    assert title.hints["bold"] is True
    poem, = extract_poems_from_file(path).poems
    assert poem.title == "Дорога"
    assert poem.stanzas[0][0].text == VERSE[0]


def test_nonbreaking_hyphen_is_preserved(tmp_path):
    path = tmp_path / "hyphen.docx"
    write_docx(path, "<w:p><w:r><w:t>Кто</w:t><w:noBreakHyphen/><w:t>то</w:t></w:r></w:p>")
    line, = read_docx(path).document.lines
    assert line.text == "Кто‑то"


def test_runs_tabs_breaks_and_page_number(tmp_path):
    path = tmp_path / "parts.docx"
    write_docx(path, """
      <w:p>
        <w:r><w:tab/><w:t>Ти</w:t></w:r>
        <w:r><w:t>хо</w:t><w:cr/></w:r>
        <w:r><w:rPr><w:i/><w:rFonts w:ascii="Arial"/></w:rPr><w:t>Вечер</w:t></w:r>
        <w:r><w:footnoteReference w:id="1"/></w:r>
        <w:r><w:fldChar w:fldCharType="begin"/></w:r>
        <w:r><w:instrText>PAGE</w:instrText></w:r>
        <w:r><w:fldChar w:fldCharType="separate"/></w:r>
        <w:r><w:t>99</w:t></w:r>
        <w:r><w:fldChar w:fldCharType="end"/></w:r>
      </w:p>""")
    with ZipFile(path, "a") as doc:
        doc.writestr("word/footnotes.xml", "<footnotes>Сноска</footnotes>")
        doc.writestr("word/footer1.xml", "<footer>Номер страницы</footer>")
    first, second = read_docx(path).document.lines
    assert (first.text, first.indent) == ("\tТихо", "\t")
    assert second.text == "Вечер"
    assert second.hints["italic"] is True
    assert second.hints["font"] == "Arial"


def test_staircase(samples):
    lines = read_docx(samples / "stairs.docx").document.lines
    assert [line.text for line in lines] == ["Я слушаю", "как дождь", "по крыше,"]
    assert [line.indent for line in lines] == ["", "    ", "        "]
    assert [line.hints["left_twips"] for line in lines] == [0, 480, 960]


def test_columns_are_read_top_to_bottom(samples):
    result = read_docx(samples / "columns.docx")
    assert [w.code for w in result.warnings] == ["docx_columns"]
    lines = result.document.lines
    assert [line.source.section_id for line in lines] == ["table1:column1"] * 4 + ["table1:column2"] * 4
    assert [line.source.start_line for line in lines] == [1, 2, 3, 4] * 2
    assert lines[0].text == "Тихо вечер догорает,"
    assert lines[4].text == "Quietly the evening fades,"


def test_partial_document_keeps_text_and_warns(tmp_path):
    path = tmp_path / "frame.docx"
    write_docx(path, """<w:p><w:r><w:t>Текст</w:t><w:drawing><w:txbxContent>
        <w:p><w:r><w:t>В рамке</w:t></w:r></w:p>
    </w:txbxContent></w:drawing></w:r></w:p>""")
    result = read_docx(path)
    assert [line.text for line in result.document.lines] == ["Текст"]
    assert result.warnings[0].code == "docx_partial"


def test_corrupt_archive_has_no_partial_result(tmp_path):
    path = tmp_path / "broken.docx"
    path.write_bytes(b"PK broken")
    result = read_docx(path)
    assert result.document is None
    assert result.errors[0].code == "invalid_docx"
