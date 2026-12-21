"""K4. Извлечение стихотворений из FB2 с неполной разметкой."""

from collections.abc import Iterable
from dataclasses import replace
from itertools import groupby

from .models import Document, ExtractionResult, Fb2Section, Line, Poem, SourceFormat, SourceRef, Status
from .ports import Detector


def _line_refs(poems: Iterable[Poem]) -> set[SourceRef]:
    return {line.source for poem in poems for stanza in poem.stanzas for line in stanza}


def _marked_poems(lines: list[Line], detected: list[Poem], tagged: Poem | None) -> list[Poem]:
    if not detected:
        return []

    # Сверяем все координаты строк. По одним границам нельзя проверить,
    # что K5 не пропустил абзац внутри строфы или не включил лишнюю строку.
    if tagged is not None and _line_refs([tagged]) == _line_refs(detected):
        return [tagged]

    title = next((str(line.hints["poem_title"]) for line in lines if "poem_title" in line.hints), None)
    recovered: list[Poem] = []
    for poem in detected:
        # K2 видит соседние строки как цельный блок. Разделяем его по
        # границам stanza, которые K5 записал в подсказки каждой строки.
        stanzas = [
            list(part)
            for stanza in poem.stanzas
            for _, part in groupby(stanza, key=lambda line: line.hints.get("stanza_index"))
        ]
        recovered.append(replace(
            poem,
            stanzas=stanzas,
            title=title or poem.title,
            author=tagged.author if tagged is not None else poem.author,
            translator=tagged.translator if tagged is not None else poem.translator,
            year=tagged.year if tagged is not None else poem.year,
        ))
    return recovered


def extract_fb2(sections: Iterable[Fb2Section], detector: Detector) -> ExtractionResult:
    """Собрать проверенный список стихотворений для файловой ветки K1."""
    poems: list[Poem] = []
    # Читаем поток до конца. Если K5 встретит ошибку после первой секции,
    # исключение дойдёт до K1, который вернёт ошибку всего запроса.
    for section in sections:
        candidates = {
            poem.stanzas[0][0].hints.get("poem_start_line"): poem
            for poem in section.candidates
        }
        # Границы poem отделяют размеченное произведение от соседних
        # абзацев. Исходные Line, координаты и метаданные секции сохраняются.
        for poem_start, group in groupby(section.lines, key=lambda line: line.hints.get("poem_start_line")):
            lines = list(group)
            detected = detector(Document(section.section_id, SourceFormat.FB2, lines, section.metadata))
            if poem_start is not None:
                detected = _marked_poems(lines, detected, candidates.get(poem_start))
            poems.extend(detected)

    return ExtractionResult(Status.OK, poems=poems)
