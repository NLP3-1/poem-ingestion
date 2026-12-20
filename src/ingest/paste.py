"""K6. Приём одного стихотворения и подсказки для режимов K7."""

import re
from dataclasses import replace

from .models import (
    Document,
    ExtractionResult,
    InputKind,
    Line,
    Message,
    PoemMetadata,
    SourceFormat,
    SourceRef,
    Status,
)
from .ports import Detector


_WORD = re.compile(r"[^\W\d_]+(?:[-‑‐][^\W\d_]+)*")
_SEPARATOR = re.compile(r"\s+[—–-]\s+|[,/]")
_PUNCTUATION = " \t«»“”„\"'()[]….,!?:;"


def _normalize(text: str) -> str:
    return text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def classify_input(text: str) -> InputKind:
    """Рекомендует режим, окончательный выбор остаётся за пользователем."""
    # Ударение убираем только при выборе подсказки, исходный текст сохраняется.
    normalized = _normalize(text).replace("\u0301", "")
    rows = [row.strip() for row in normalized.split("\n") if row.strip()]
    if not rows:
        return InputKind.UNKNOWN
    if len(rows) > 1:
        if sum(bool(_WORD.search(row)) for row in rows) >= 2:
            return InputKind.POEM
        return InputKind.UNKNOWN

    parts = _SEPARATOR.split(rows[0].strip(_PUNCTUATION))
    if not all(_WORD.fullmatch(part.strip(_PUNCTUATION)) for part in parts):
        return InputKind.UNKNOWN
    return InputKind.WORD if len(parts) == 1 else InputKind.RHYME


def _document(text: str) -> Document:
    lines = []
    for number, row in enumerate(_normalize(text).removesuffix("\n").split("\n"), start=1):
        content = row.rstrip(" \t\u00a0")
        lines.append(Line(
            source=SourceRef(SourceFormat.RAW_TEXT, "main", number, number),
            text=content,
            indent=content[:len(content) - len(content.lstrip(" \t"))],
            is_blank=not content.strip(),
        ))
    return Document("paste", SourceFormat.RAW_TEXT, lines)


def _prompt(text: str, code: str, message: str, mode: InputKind | None = None) -> ExtractionResult:
    return ExtractionResult(
        Status.NEEDS_INPUT,
        prompt=Message(code, message),
        original_text=text,
        recommended_mode=mode,
    )


def submit_poem(
    text: str, find_poems: Detector, metadata: PoemMetadata | None = None
) -> ExtractionResult:
    """Предоставить K2 исходные границы строк и принять ровно один результат."""
    document = _document(text)
    if all(line.is_blank for line in document.lines):
        return _prompt(text, "empty_poem", "Вставьте текст одного стихотворения.")

    poems = find_poems(document)
    if len(poems) > 1:
        return _prompt(text, "multiple_poems", "Найдено несколько стихотворений. Оставьте только одно.")
    if not poems:
        kind = classify_input(text)
        if kind == InputKind.WORD:
            return _prompt(text, "try_word", "Введено одно слово. Перейти в режим слова?", kind)
        if kind == InputKind.RHYME:
            return _prompt(text, "try_rhyme", "Похоже на набор слов. Перейти в режим рифмы?", kind)
        return _prompt(text, "poem_not_found", "Не удалось выделить стихотворение. Проверьте разбиение на строки.")

    poem = poems[0]
    if metadata is not None:
        poem = replace(
            poem,
            title=metadata.title if metadata.title is not None else poem.title,
            author=metadata.author if metadata.author is not None else poem.author,
            translator=metadata.translator if metadata.translator is not None else poem.translator,
            year=metadata.year if metadata.year is not None else poem.year,
        )
    return ExtractionResult(Status.OK, poems=[poem])
