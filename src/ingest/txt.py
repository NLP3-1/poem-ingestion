import codecs
import re
from pathlib import Path

from .file_validation import looks_like_fb2, upload_limit_error
from .models import ArchiveLimits, Document, Line, Message, ReadResult, SourceFormat, SourceRef


_BINARY_HEADERS = (
    b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
    b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"%PDF-", b"\x1f\x8b",
    b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x7fELF", b"SQLite format 3\x00",
)
_CONTROL_BYTES = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WRONG_ENCODING = Message("invalid_encoding", "Сохраните TXT в кодировке UTF-8 и загрузите его снова.")
_BINARY_FILE = Message("binary_file", "Файл не похож на текстовый TXT. Загрузите текст в UTF-8, DOCX или FB2.")


def read_txt(path: Path, *, max_upload_bytes: int = ArchiveLimits().max_upload_bytes) -> ReadResult:
    """Читает UTF-8, сохраняя текст и номера строк в исходном файле."""
    try:
        with path.open("rb") as stream:
            data = stream.read(max_upload_bytes + 1)
    except FileNotFoundError:
        return ReadResult(errors=[Message("file_not_found", "Файл не найден. Загрузите его снова.")])
    except OSError:
        return ReadResult(errors=[Message("unreadable_file", "Не удалось прочитать TXT. Проверьте доступ к файлу.")])

    if len(data) > max_upload_bytes:
        return ReadResult(errors=[upload_limit_error(max_upload_bytes).diagnostic])
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE, codecs.BOM_UTF32_BE)):
        return ReadResult(errors=[_WRONG_ENCODING])
    if data.startswith(_BINARY_HEADERS) or _CONTROL_BYTES.search(data):
        return ReadResult(errors=[_BINARY_FILE])
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return ReadResult(errors=[_WRONG_ENCODING])
    if not text.strip():
        return ReadResult(errors=[Message("empty_file", "Файл пуст. Загрузите TXT с текстом.")])
    if text.lstrip().startswith("<") and looks_like_fb2(data):
        return ReadResult(errors=[
            Message("format_mismatch", "Содержимое файла имеет формат FB2. Загрузите его с расширением .fb2.")
        ])

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for number, original in enumerate(normalized.removesuffix("\n").split("\n"), start=1):
        indent_length = len(original) - len(original.lstrip(" \t"))
        lines.append(Line(
            source=SourceRef(SourceFormat.TXT, "main", number, number),
            text=original,
            indent=original[:indent_length],
            is_blank=not original.strip(),
        ))
    return ReadResult(document=Document(str(path), SourceFormat.TXT, lines, {"filename": path.name}))
