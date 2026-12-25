"""К3. Чтение строк основного текста и таблиц DOCX."""

from collections import defaultdict
from pathlib import Path
from posixpath import basename, dirname, join
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from .file_validation import _WORD_DOCUMENT_TAGS, _InvalidXml, _docx_main_part, _docx_related_parts
from .models import ArchiveLimits, Document, Line, Message, ReadResult, SourceFormat, SourceRef
from .ports import ReadError


_STYLE_RELATIONS = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/styles",
}


def _properties(element: ET.Element) -> dict:
    """Свойства стиля, абзаца или фрагмента текста. Размер шрифта в Word задан в полупунктах."""
    hints = {}
    alignment = element.find("pPr/jc")
    if alignment is not None:
        hints["alignment"] = alignment.get("val", "")
    indent = element.find("pPr/ind")
    if indent is not None:
        if "start" in indent.attrib or "left" in indent.attrib:
            hints["left_twips"] = int(indent.get("start", indent.get("left", 0)))
        if "firstLine" in indent.attrib or "hanging" in indent.attrib:
            hints["first_twips"] = int(indent.get("firstLine", 0)) - int(indent.get("hanging", 0))
    font = element.find("rPr/rFonts")
    if font is not None:
        name = font.get("ascii") or font.get("hAnsi") or font.get("cs")
        if name:
            hints["font"] = name
    size = element.find("rPr/sz")
    if size is not None and size.get("val", "").isdigit():
        hints["font_size_pt"] = int(size.get("val")) / 2
    for tag, key in (("i", "italic"), ("b", "bold")):
        flag = element.find("rPr/" + tag)
        if flag is not None:
            hints[key] = flag.get("val") not in ("0", "false", "off")
    return hints


def _short_tags(root: ET.Element, namespace: str) -> ET.Element:
    """Оставляет короткие имена только для элементов Word, включая строгий формат OOXML."""
    for node in root.iter():
        node.tag = node.tag.removeprefix(namespace)
        if node.attrib:
            node.attrib = {key.removeprefix(namespace): value for key, value in node.attrib.items()}
    return root


def _styles(archive: ZipFile, main_part: str, namespace: str) -> dict[str, dict]:
    directory = dirname(main_part)
    relationships = join(directory, "_rels", basename(main_part) + ".rels")
    names = archive.namelist()
    targets = []
    if relationships in names:
        with archive.open(relationships) as stream:
            targets = list(_docx_related_parts(
                stream, ArchiveLimits().max_unpacked_bytes, _STYLE_RELATIONS, source_dir=directory
            ))
    if len(targets) > 1:
        raise _InvalidXml
    part = targets[0] if targets else join(directory, "styles.xml")
    if not targets and part not in names:
        return {}

    definitions = {}
    parents = {}
    root = ET.fromstring(archive.read(part))
    for style in _short_tags(root, namespace).findall("style"):
        key = style.get("styleId", "")
        name = style.find("name")
        definitions[key] = _properties(style)
        definitions[key]["style"] = name.get("val", key) if name is not None else key
        parent = style.find("basedOn")
        parents[key] = parent.get("val", "") if parent is not None else ""

    styles = {}
    for key in definitions:
        chain = []
        seen = set()
        current = key
        while current in definitions and current not in styles:
            if current in seen:
                raise _InvalidXml
            seen.add(current)
            chain.append(current)
            current = parents[current]
        for item in reversed(chain):
            inherited = styles.get(parents[item], {})
            hints = inherited | definitions[item]
            if inherited:
                base_name = inherited["style"]
                base_styles = inherited.get("base_styles", "")
                hints["base_styles"] = f"{base_name}\n{base_styles}".rstrip("\n")
            styles[item] = hints
    return styles


def _paragraph(paragraph: ET.Element, styles: dict):
    style = paragraph.find("pPr/pStyle")
    key = style.get("val", "") if style is not None else "Normal"
    base = styles.get(key, {"style": key}) | _properties(paragraph)
    hints = base.copy()
    pieces = []
    in_field = False
    skipped_field = False
    first_run = True

    # Оформление может разбить одно слово на несколько w:r. Пробелы между ними не добавляем.
    for run in _runs(paragraph):
        for item in run:
            if item.tag == "fldChar":
                in_field = item.get("fldCharType") != "end"
                skipped_field = True
            elif in_field:
                continue
            elif item.tag == "t" and item.text:
                if first_run and item.text.strip():
                    hints.update(_properties(run))
                    first_run = False
                pieces.append(item.text.replace("\r", "").replace("\n", " "))
            elif item.tag == "tab":
                pieces.append("\t")
            elif item.tag == "noBreakHyphen":
                pieces.append("\u2011")
            elif item.tag == "cr" or (item.tag == "br" and item.get("type", "textWrapping") == "textWrapping"):
                yield "".join(pieces), hints
                pieces = []
                hints = base.copy()
                first_run = True
                skipped_field = False
    if pieces or (not skipped_field and paragraph.find("fldSimple") is None):
        yield "".join(pieces), hints


def _runs(paragraph):
    for child in paragraph:
        if child.tag == "r":
            yield child
        elif child.tag in ("hyperlink", "ins", "smartTag"):
            yield from child.findall("r")
        elif child.tag == "sdt":
            yield from child.findall("sdtContent/r")


def _lines(body: ET.Element, styles: dict, warnings: list[Message]) -> list[Line]:
    lines = []
    numbers = defaultdict(int)

    def add(paragraph, section):
        for index, (text, hints) in enumerate(_paragraph(paragraph, styles)):
            numbers[section] += 1
            number = numbers[section]
            source = SourceRef(SourceFormat.DOCX, section, number, number)
            # У К2 отступ строковый. Сохраняем точное значение Word в hints.
            twips = hints.get("left_twips", 0)
            if index == 0:
                twips += hints.get("first_twips", 0)
            spaces = max(0, min(256, (twips + 60) // 120))
            prefix = text[:len(text) - len(text.lstrip(" \t"))]
            lines.append(Line(source, text, " " * spaces + prefix, not text.strip(), hints))

    table_number = 0
    for block in body:
        if block.tag == "p":
            add(block, "main")
        elif block.tag == "sdt":
            for p in block.findall("sdtContent/p"):
                add(p, "main")
        elif block.tag == "tbl":
            table_number += 1
            columns = defaultdict(list)
            for row in block.findall("tr"):
                before = row.find("trPr/gridBefore")
                column = 1 + int(before.get("val", 0)) if before is not None else 1
                for cell in row.findall("tc"):
                    columns[column].extend(cell.findall("p"))
                    span = cell.find("tcPr/gridSpan")
                    column += int(span.get("val", 1)) if span is not None else 1
            if len(columns) > 1:
                warnings.append(Message("docx_columns", f"Таблица {table_number} разобрана по колонкам."))
            for column, paragraphs in sorted(columns.items()):
                for p in paragraphs:
                    add(p, f"table{table_number}:column{column}")
    if body.find(".//txbxContent") is not None or body.find(".//tc/tbl") is not None:
        warnings.append(Message("docx_partial", "Текст в рамках или вложенных таблицах пропущен."))
    return lines


def _metadata(archive: ZipFile, path: Path) -> dict:
    metadata = {"filename": path.name}
    if "docProps/core.xml" in archive.namelist():
        core = ET.fromstring(archive.read("docProps/core.xml"))
        for tag, key in (("creator", "author"), ("created", "created"), ("modified", "modified")):
            value = core.findtext("{*}" + tag)
            if value:
                metadata[key] = value
    return metadata


def read_docx(path: Path) -> ReadResult:
    """Читает проверенный К1 файл. Поиск стихов в готовом документе выполняет К2."""
    warnings = []
    try:
        with ZipFile(path) as archive:
            with archive.open("_rels/.rels") as stream:
                part = _docx_main_part(stream, ArchiveLimits().max_unpacked_bytes)
            root = ET.fromstring(archive.read(part))
            if root.tag not in _WORD_DOCUMENT_TAGS:
                raise ValueError
            namespace = root.tag.removesuffix("document")
            body = _short_tags(root, namespace).find("body")
            if body is None:
                raise ValueError
            styles = _styles(archive, part, namespace)
            lines = _lines(body, styles, warnings)
            metadata = _metadata(archive, path)
    except FileNotFoundError:
        return ReadResult(errors=[Message("file_not_found", "Файл не найден. Загрузите его снова.")])
    except ReadError as error:
        return ReadResult(errors=[error.diagnostic])
    except (BadZipFile, ET.ParseError, _InvalidXml, ValueError, LookupError, EOFError, RuntimeError, ZlibError, OverflowError):
        return ReadResult(errors=[Message("invalid_docx", "Не удалось прочитать DOCX. Загрузите исправную копию.")])
    except OSError:
        return ReadResult(errors=[Message("unreadable_file", "Не удалось открыть DOCX. Проверьте доступ к файлу.")])

    document = Document(str(path), SourceFormat.DOCX, lines, metadata)
    return ReadResult(document=document, warnings=warnings)
