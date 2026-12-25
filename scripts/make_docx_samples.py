"""Создать небольшие DOCX для проверки К3 без установленного Word."""

from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile


WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml"
TITLE = "Дорога"
VERSE = [
    "У крыльца осталась тень,",
    "И в траве блестит ручей.",
    "Начинается мой день",
    "Под негромкий свист грачей.",
    "",
    "За лесами тихий дом,",
    "Над трубой плывёт звезда.",
    "Я вернусь к нему потом,",
    "Как уляжется вода.",
]
STYLES = f"""<w:styles xmlns:w="{WORD}">
  <w:style w:type="paragraph" w:styleId="PoemTitle">
    <w:name w:val="Title"/>
    <w:pPr><w:jc w:val="center"/></w:pPr>
    <w:rPr><w:b/><w:sz w:val="32"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Verse"><w:name w:val="Verse"/></w:style>
</w:styles>"""
CORE = """<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
    xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <dc:creator>Редактор</dc:creator>
  <dcterms:created xsi:type="dcterms:W3CDTF">2026-01-01T00:00:00Z</dcterms:created>
</cp:coreProperties>"""


def paragraph(text, properties=""):
    runs = "<w:br/>".join(f'<w:t xml:space="preserve">{escape(line)}</w:t>' for line in text.split("\n"))
    return f"<w:p><w:pPr>{properties}</w:pPr><w:r>{runs}</w:r></w:p>"


def write_docx(path, body):
    """Упаковать основной текст, стили, свойства и колонтитул в обычный DOCX."""
    with ZipFile(path, "x", ZIP_DEFLATED) as doc:
        doc.writestr("[Content_Types].xml", f"""
          <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
            <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
            <Default Extension="xml" ContentType="application/xml"/>
            <Override PartName="/word/document.xml" ContentType="{MIME}.document.main+xml"/>
            <Override PartName="/word/styles.xml" ContentType="{MIME}.styles+xml"/>
            <Override PartName="/word/header1.xml" ContentType="{MIME}.header+xml"/>
            <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
          </Types>""")
        doc.writestr("_rels/.rels", f"""
          <Relationships xmlns="{PACKAGE}">
            <Relationship Id="rId1" Type="{REL}/officeDocument" Target="word/document.xml"/>
            <Relationship Id="rId2" Type="{PACKAGE}/metadata/core-properties" Target="docProps/core.xml"/>
          </Relationships>""")
        doc.writestr("word/_rels/document.xml.rels", f"""
          <Relationships xmlns="{PACKAGE}">
            <Relationship Id="rId1" Type="{REL}/styles" Target="styles.xml"/>
            <Relationship Id="rId2" Type="{REL}/header" Target="header1.xml"/>
          </Relationships>""")
        doc.writestr("word/document.xml", f"""<w:document xmlns:w="{WORD}" xmlns:r="{REL}">
          <w:body>{body}<w:sectPr><w:headerReference w:type="default" r:id="rId2"/></w:sectPr></w:body>
        </w:document>""")
        doc.writestr("word/styles.xml", STYLES)
        doc.writestr("docProps/core.xml", CORE)
        doc.writestr("word/header1.xml", f'<w:hdr xmlns:w="{WORD}">{paragraph("Сборник")}</w:hdr>')


def make_samples(folder):
    folder.mkdir(parents=True, exist_ok=True)
    title = paragraph(TITLE, '<w:pStyle w:val="PoemTitle"/>')
    paragraphs = "".join(paragraph(line) for line in VERSE)
    write_docx(folder / "breaks.docx", title + paragraph("\n".join(VERSE)))
    write_docx(folder / "paragraphs.docx", paragraphs)
    write_docx(folder / "title.docx", title + paragraphs)
    write_docx(folder / "prose.docx", paragraph("До следующего поезда оставалось почти два часа. Мария решила подождать у знакомых."))
    stairs = ["Я слушаю", "как дождь", "по крыше,"]
    write_docx(folder / "stairs.docx", "".join(
        paragraph(line, f'<w:ind w:left="{index * 480}"/>') for index, line in enumerate(stairs)
    ))
    original = ["Тихо вечер догорает,", "Свет ложится на порог.", "Ветер листья поднимает,", "Сад укрылся между строк."]
    translation = [
        "Quietly the evening fades,",
        "Light falls on the doorstep.",
        "The wind lifts the leaves,",
        "The garden hides between the lines.",
    ]
    verse_style = '<w:pStyle w:val="Verse"/>'
    rows = "".join(
        f"<w:tr><w:tc>{paragraph(left, verse_style)}</w:tc><w:tc>{paragraph(right, verse_style)}</w:tc></w:tr>"
        for left, right in zip(original, translation)
    )
    grid = '<w:tblGrid><w:gridCol w:w="4400"/><w:gridCol w:w="4400"/></w:tblGrid>'
    write_docx(folder / "columns.docx", f"<w:tbl>{grid}{rows}</w:tbl>")


if __name__ == "__main__":
    folder = Path(__file__).resolve().parents[1] / "samples" / "docx"
    if any((folder / f"{name}.docx").exists() for name in ("breaks", "paragraphs", "title", "prose", "stairs", "columns")):
        print("Примеры уже существуют. Сохранённые файлы оставлены без изменений.")
    else:
        make_samples(folder)
