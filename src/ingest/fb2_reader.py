"""K5. Потоковое чтение FB2 и передача размеченных участков в K4."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from lzma import LZMAError
from pathlib import Path
from typing import BinaryIO
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from .file_validation import upload_limit_error
from .models import ArchiveLimits, Fb2Section, Line, Poem, SourceFormat, SourceRef
from .ports import ReadError


_NS = "{http://www.gribuser.ru/xml/fictionbook/2.0}"
_TRANSLATION = re.compile(r"^(?:перевод(?:чик)?|пер\.)\s*(?::|[—–-]|\s)\s*", re.I)


def _text(element: ET.Element) -> str:
    return "".join(element.itertext())


def _person(element: ET.Element) -> str:
    parts = [element.findtext(key, "").strip() for key in ("first-name", "middle-name", "last-name")]
    return " ".join(part for part in parts if part) or element.findtext("nickname") or _text(element).strip()


def _book_info(info: ET.Element) -> dict[str, object]:
    result: dict[str, object] = {}
    for key in ("book-title", "lang", "src-lang", "date"):
        field = info.find(key)
        if field is not None:
            result[key] = field.get("value") or _text(field).strip()
    for key in ("author", "translator"):
        people = [_person(child) for child in info.findall(key)]
        if people:
            result[key] = people
    return result


def _poem_metadata(poem: ET.Element) -> tuple[str | None, str | None, str | None, str | None]:
    titles = [_text(p).strip() for p in poem.findall("title/p")]
    title = "\n".join(titles) or poem.findtext("title", "").strip()
    authors = []
    translators = []
    for child in poem:
        if child.tag == "text-author":
            name = _text(child).strip()
            if _TRANSLATION.match(name) or child.get("role") == "translator":
                translators.append(_TRANSLATION.sub("", name))
            elif name:
                authors.append(name)
        elif child.tag == "translator":
            translators.append(_person(child))
    date = poem.find("date")
    raw_date = (date.get("value") or _text(date).strip()) if date is not None else None
    return title or None, ", ".join(authors) or None, ", ".join(translators) or None, raw_date


def _line(
    section: Fb2Section, element: ET.Element, *, poem_start_line: int | None = None, title: bool = False
) -> Line:
    number = len(section.lines) + 1
    text = _text(element)
    if "\n" in text or "\r" in text:
        # One FB2 element represents one line even if its XML text is wrapped.
        physical_lines = re.split(r"\r\n?|\n", text)
        first = physical_lines[0]
        indent = first[:len(first) - len(first.lstrip(" \t"))] if first.strip() else ""
        fragments = (part.strip(" \t") for part in physical_lines)
        text = indent + " ".join(part for part in fragments if part)
    hints: dict[str, str | int | float | bool] = {"tag": element.tag}
    if poem_start_line is not None:
        hints["in_poem"] = True
        hints["poem_start_line"] = poem_start_line
    if title or element.tag in ("title", "subtitle"):
        hints["is_title"] = True
    line = Line(
        source=SourceRef(SourceFormat.FB2, section.section_id, number, number),
        text=text,
        indent=text[:len(text) - len(text.lstrip(" \t"))],
        is_blank=not text.strip(),
        hints=hints,
    )
    section.lines.append(line)
    return line


def _add_poem(section: Fb2Section, poem: ET.Element) -> None:
    poem_start_line = len(section.lines) + 1
    stanza_index = 0
    stanzas: list[list[Line]] = []
    for child in poem:
        if child.tag == "stanza":
            stanza_index += 1
            stanza = []
            for item in child:
                if item.tag in ("v", "p", "empty-line", "subtitle", "title"):
                    line = _line(section, item, poem_start_line=poem_start_line)
                    line.hints["stanza_index"] = stanza_index
                    if item.tag == "v" and not line.is_blank:
                        stanza.append(line)
            if stanza:
                stanzas.append(stanza)
        elif child.tag in ("v", "p", "empty-line", "subtitle"):
            # Неполную разметку сохраняем для проверки детектором в K4.
            _line(section, child, poem_start_line=poem_start_line)
    if len(section.lines) < poem_start_line:
        return

    title, author, translator, date = _poem_metadata(poem)
    year_match = re.search(r"(?<!\d)(\d{4})(?!\d)", date or "")
    year = int(year_match[1]) if year_match else None
    hints = section.lines[poem_start_line - 1].hints
    for key, value in (
        ("poem_title", title),
        ("poem_author", author),
        ("poem_translator", translator),
        ("poem_year", year),
    ):
        if value is not None:
            hints[key] = value
    if not stanzas:
        return

    first, last = stanzas[0][0], stanzas[-1][-1]
    if date:
        first.hints["date"] = date
    section.candidates.append(Poem(
        source=SourceRef(SourceFormat.FB2, section.section_id, first.source.start_line, last.source.end_line),
        stanzas=stanzas,
        title=title,
        author=author,
        translator=translator,
        year=year,
    ))


class _Sections:
    """Собирает дерево только для текущего текстового блока, вне binary."""

    def __init__(self) -> None:
        self.ready: list[Fb2Section] = []
        self._book: dict[str, object] = {}
        self._current: Fb2Section | None = None
        self._order = 0
        self._path: list[str] = []
        self._builder: ET.TreeBuilder | None = None
        self._block_start = 0
        self._skip = 0

    def _flush(self) -> None:
        if self._current is not None and self._current.lines:
            self.ready.append(self._current)
        self._current = None

    def _accept(self, block: ET.Element) -> None:
        if block.tag == "title-info":
            self._book = _book_info(block)
            return
        if self._current is None:
            self._order += 1
            self._current = Fb2Section(f"body/{self._order}", self._order, [], dict(self._book))
        if block.tag == "poem":
            _add_poem(self._current, block)
        elif block.tag == "title" and block.findall("p"):
            for p in block.findall("p"):
                _line(self._current, p, title=True)
        else:
            _line(self._current, block)

    def start(self, tag: str, attrs: dict[str, str]) -> None:
        tag = tag.removeprefix(_NS)
        if not self._path and tag != "FictionBook":
            raise ValueError("Ожидался FictionBook")
        self._path.append(tag)
        if self._skip or tag == "binary":
            self._skip += 1
            return
        if self._builder is None:
            in_body = len(self._path) >= 2 and self._path[1] == "body"
            if in_body and tag in ("section", "body"):
                # До и после дочерней секции родитель выдает разные участки.
                self._flush()
            is_info = self._path == ["FictionBook", "description", "title-info"]
            is_block = in_body and tag in ("poem", "p", "v", "empty-line", "title", "subtitle")
            if not (is_info or is_block):
                return
            self._builder = ET.TreeBuilder()
            self._block_start = len(self._path)
        self._builder.start(tag, attrs)

    def data(self, text: str) -> None:
        if self._builder is not None and not self._skip:
            self._builder.data(text)

    def end(self, _tag: str) -> None:
        tag = self._path.pop()
        if self._skip:
            self._skip -= 1
        elif self._builder is not None:
            self._builder.end(tag)
            if len(self._path) < self._block_start:
                block = self._builder.close()
                self._builder = None
                self._accept(block)
        elif tag in ("section", "body"):
            self._flush()

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise ValueError("DTD не поддерживается")


@contextmanager
def _open_book(path: Path) -> Iterator[BinaryIO]:
    if path.suffix.lower() != ".zip":
        with path.open("rb") as stream:
            yield stream
        return
    with ZipFile(path) as archive:
        books = [
            entry for entry in archive.infolist()
            if not entry.is_dir() and entry.filename.lower().endswith(".fb2")
        ]
        if len(books) != 1:
            raise ReadError(
                "fb2_zip_member_count",
                "В архиве должен быть один FB2. Оставьте нужную книгу и загрузите архив снова.",
            )
        with archive.open(books[0]) as stream:
            yield stream


def read_fb2(path: Path, limits: ArchiveLimits) -> Iterator[Fb2Section]:
    """Выдать секции по порядку. Ошибка в конце потока отменяет весь результат."""
    target = _Sections()
    parser = ET.XMLParser(target=target)
    remaining = limits.max_unpacked_bytes
    try:
        if path.stat().st_size > limits.max_upload_bytes:
            raise upload_limit_error(limits.max_upload_bytes)
        with _open_book(path) as stream:
            while chunk := stream.read(min(65536, remaining + 1)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ReadError(
                        "unpacked_limit_exceeded",
                        f"Размер распакованных данных превышает лимит ({limits.max_unpacked_bytes} байт). "
                        "Загрузите меньший документ или отрывок в TXT.",
                    )
                parser.feed(chunk)
                yield from target.ready
                target.ready.clear()
            parser.close()
    except (ET.ParseError, BadZipFile, ValueError, LookupError, EOFError, RuntimeError, ZlibError, LZMAError) as exc:
        raise ReadError("invalid_fb2", "Не удалось прочитать FB2. Загрузите исправный FB2 или архив FB2.ZIP.") from exc
    except OSError as exc:
        raise ReadError("unreadable_file", "Не удалось прочитать книгу. Проверьте доступ к файлу.") from exc
