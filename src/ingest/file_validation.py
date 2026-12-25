import stat
from collections import Counter
from collections.abc import Collection, Iterator
from io import BytesIO
from lzma import LZMAError
from pathlib import Path
from posixpath import join, normpath, splitext
from typing import BinaryIO
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from .models import ArchiveLimits, SourceFormat
from .ports import ReadError


_SUFFIXES = {
    ".txt": SourceFormat.TXT,
    ".docx": SourceFormat.DOCX,
    ".fb2": SourceFormat.FB2,
    ".fb2.zip": SourceFormat.FB2,
}
_FB2_ROOTS = {"FictionBook", "{http://www.gribuser.ru/xml/fictionbook/2.0}FictionBook"}
_CONTENT_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_RELATIONSHIPS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_WORD_NAMESPACES = (
    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
    "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
)
_WORD_DOCUMENT_TAGS = {namespace + "document" for namespace in _WORD_NAMESPACES}
_WORD_BODY_TAGS = {namespace + "body" for namespace in _WORD_NAMESPACES}
_OFFICE_DOCUMENT_RELATIONS = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument",
}
_DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


class _InvalidXml(Exception):
    pass


class _RootChecked(Exception):
    """Останавливает проверку FB2 после чтения корневого элемента."""


class _XmlElements:
    def __init__(self, roots: Collection[str], root_only: bool) -> None:
        self.roots = roots
        self.root_only = root_only
        self.depth = 0
        self.elements: list[tuple[str, dict[str, str]]] = []

    def start(self, tag: str, attributes: dict[str, str]) -> None:
        if self.depth == 0 and tag not in self.roots:
            raise _InvalidXml
        if self.depth < 2:
            self.elements.append((tag, attributes))
        if self.root_only:
            raise _RootChecked
        self.depth += 1

    def end(self, _tag: str) -> None:
        self.depth -= 1

    def doctype(self, _name: str, _public_id: str | None, _system_id: str | None) -> None:
        raise _InvalidXml


def _xml_elements(
    stream: BinaryIO,
    roots: Collection[str],
    max_bytes: int,
    *,
    root_only: bool = False,
) -> Iterator[tuple[str, dict[str, str]]]:
    """Читает корневой элемент и его непосредственных потомков порциями."""
    target = _XmlElements(roots, root_only)
    parser = ElementTree.XMLParser(target=target)
    remaining = max_bytes
    try:
        while chunk := stream.read(min(65536, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                raise _unpacked_limit(max_bytes)
            parser.feed(chunk)
            yield from target.elements
            target.elements.clear()
        parser.close()
    except _RootChecked:
        pass
    yield from target.elements


def _docx_related_parts(
    stream: BinaryIO, max_bytes: int, relation_types: Collection[str], *, source_dir: str = ""
) -> Iterator[str]:
    for tag, attributes in _xml_elements(stream, {_RELATIONSHIPS + "Relationships"}, max_bytes):
        if tag != _RELATIONSHIPS + "Relationship" or attributes.get("Type") not in relation_types:
            continue
        if attributes.get("TargetMode", "Internal") != "Internal":
            raise _InvalidXml
        target = urlsplit(attributes.get("Target", ""))
        if target.scheme or target.netloc or target.query or target.fragment or not target.path:
            raise _InvalidXml
        if "\\" in target.path or target.path.endswith("/"):
            raise _InvalidXml
        path = target.path
        part = normpath(path[1:] if path.startswith("/") else join(source_dir, path))
        if part in (".", "..") or part.startswith(("/", "../")):
            raise _InvalidXml
        yield part


def _docx_main_part(stream: BinaryIO, max_bytes: int) -> str:
    parts = list(_docx_related_parts(stream, max_bytes, _OFFICE_DOCUMENT_RELATIONS))
    if len(parts) != 1:
        raise _InvalidXml
    return parts[0]


def _check_docx_content_type(stream: BinaryIO, part: str, max_bytes: int) -> None:
    overrides: list[str] = []
    defaults: list[str] = []
    part_name = "/" + part
    extension = splitext(part)[1].removeprefix(".").lower()

    for tag, attributes in _xml_elements(stream, {_CONTENT_TYPES + "Types"}, max_bytes):
        content_type = attributes.get("ContentType", "").lower()
        if tag == _CONTENT_TYPES + "Override" and attributes.get("PartName") == part_name:
            overrides.append(content_type)
        elif (
            extension and tag == _CONTENT_TYPES + "Default"
            and attributes.get("Extension", "").lower() == extension
        ):
            defaults.append(content_type)

    if (overrides or defaults) != [_DOCX_CONTENT_TYPE]:
        raise _InvalidXml


def _check_docx_document(stream: BinaryIO, max_bytes: int) -> None:
    elements = _xml_elements(stream, _WORD_DOCUMENT_TAGS, max_bytes)
    root, _ = next(elements)
    bodies = [tag for tag, _ in elements if tag in _WORD_BODY_TAGS]
    if bodies != [root.removesuffix("document") + "body"]:
        raise _InvalidXml


def _check_docx(path: Path, max_bytes: int) -> None:
    with ZipFile(path) as archive:
        if sum(member.file_size for member in archive.infolist()) > max_bytes:
            raise _unpacked_limit(max_bytes)
        names = Counter(archive.namelist())

        def open_xml_part(name: str) -> BinaryIO:
            if names[name] != 1:
                raise _InvalidXml
            return archive.open(name)

        with open_xml_part("_rels/.rels") as stream:
            main_part = _docx_main_part(stream, max_bytes)
        with open_xml_part("[Content_Types].xml") as stream:
            _check_docx_content_type(stream, main_part, max_bytes)
        with open_xml_part(main_part) as stream:
            _check_docx_document(stream, max_bytes)


def _check_fb2_root(stream: BinaryIO, max_bytes: int) -> None:
    next(_xml_elements(stream, _FB2_ROOTS, max_bytes, root_only=True))


def _check_fb2_zip(path: Path, max_bytes: int) -> None:
    with ZipFile(path) as archive:
        books = [
            member for member in archive.infolist()
            if not member.is_dir() and member.filename.lower().endswith(".fb2")
        ]
        if len(books) != 1:
            raise ReadError(
                "fb2_zip_member_count",
                "В архиве должен быть один FB2. Оставьте нужную книгу и загрузите архив снова.",
            )
        book = books[0]
        if book.file_size > max_bytes:
            raise _unpacked_limit(max_bytes)
        with archive.open(book) as stream:
            _check_fb2_root(stream, max_bytes)


def looks_like_fb2(data: bytes) -> bool:
    try:
        _check_fb2_root(BytesIO(data), len(data))
    except (ElementTree.ParseError, _InvalidXml, LookupError, ValueError):
        return False
    return True


def upload_limit_error(max_bytes: int) -> ReadError:
    return ReadError(
        "upload_limit_exceeded",
        f"Размер файла превышает лимит загрузки ({max_bytes} байт). "
        "Загрузите отрывок или текстовую версию меньшего размера.",
    )


def _unpacked_limit(max_bytes: int) -> ReadError:
    return ReadError(
        "unpacked_limit_exceeded",
        f"Размер распакованных данных превышает лимит ({max_bytes} байт). "
        "Загрузите меньший документ или отрывок в TXT.",
    )


def validate_upload(path: Path, limits: ArchiveLimits) -> SourceFormat:
    suffix = path.suffix.lower()
    if path.name.lower().endswith(".fb2.zip"):
        suffix = ".fb2.zip"
    if suffix == ".doc":
        raise ReadError("legacy_doc", "Сохраните документ как DOCX и загрузите его снова.")
    file_format = _SUFFIXES.get(suffix)
    if file_format is None:
        raise ReadError("unsupported_format", "Загрузите файл в формате TXT, DOCX, FB2 или FB2.ZIP.")

    try:
        info = path.stat()
    except FileNotFoundError as error:
        raise ReadError("file_not_found", "Файл не найден. Выберите файл и загрузите его снова.") from error
    except (OSError, ValueError) as error:
        raise ReadError(
            "unreadable_file", "Не удалось открыть файл. Проверьте доступ к нему и загрузите его снова."
        ) from error

    if not stat.S_ISREG(info.st_mode):
        raise ReadError("unreadable_file", "Выберите обычный файл и загрузите его снова.")
    if info.st_size == 0:
        raise ReadError("empty_file", "Файл пуст. Загрузите файл с текстом.")
    if info.st_size > limits.max_upload_bytes:
        raise upload_limit_error(limits.max_upload_bytes)
    if file_format == SourceFormat.TXT:
        return file_format

    try:
        if file_format == SourceFormat.DOCX:
            _check_docx(path, limits.max_unpacked_bytes)
        elif suffix == ".fb2.zip":
            _check_fb2_zip(path, limits.max_unpacked_bytes)
        else:
            if info.st_size > limits.max_unpacked_bytes:
                raise _unpacked_limit(limits.max_unpacked_bytes)
            with path.open("rb") as stream:
                _check_fb2_root(stream, limits.max_unpacked_bytes)
    except (
        BadZipFile, ElementTree.ParseError, _InvalidXml, LookupError, ValueError,
        RuntimeError, EOFError, ZlibError, LZMAError,
    ) as error:
        if file_format == SourceFormat.DOCX:
            raise ReadError(
                "invalid_docx", "Не удалось прочитать DOCX. Загрузите исправную копию документа."
            ) from error
        raise ReadError(
            "invalid_fb2", "Не удалось прочитать FB2. Загрузите исправный FB2 или архив FB2.ZIP."
        ) from error
    except OSError as error:
        raise ReadError(
            "unreadable_file", "Не удалось прочитать файл. Проверьте доступ к нему и повторите загрузку."
        ) from error
    return file_format
