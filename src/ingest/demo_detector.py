import re
from itertools import groupby

from .models import Document, Line, Poem, SourceRef


_WORD = re.compile(r"[^\W\d_]+")
_LIST_ITEM = re.compile(r"(?:\d+[.)]|[-•–—])\s+")


def _looks_like_verse(block: list[Line]) -> bool:
    line_count = len(block)
    if line_count < 2:
        return False
    texts = [line.text.strip() for line in block]
    if all(_LIST_ITEM.match(text) for text in texts):
        return False
    words = [_WORD.findall(text) for text in texts]
    if any(not row or len(row) > 16 for row in words):
        return False
    if sum(len(row) for row in words) > 8 * line_count:
        return False

    endings = {row[-1].lower() for row in words}
    rhyming_suffixes = [word[-3:] for word in endings if len(word) >= 3]
    if len(set(rhyming_suffixes)) < len(rhyming_suffixes):
        return True

    sentence_ends = sum(text.endswith((".", "!", "?", "…")) for text in texts)
    if sentence_ends * 2 > line_count:
        return False
    if len({line.indent for line in block}) > 1:
        return True
    capitalized_lines = sum(text[0].isupper() for text in texts)
    return capitalized_lines * 2 >= line_count


def _title(block: list[Line]) -> str | None:
    if len(block) != 1:
        return None
    text = block[0].text.strip()
    if text and text[0].isupper() and not text.endswith((".", "!", "?", ",", ";", "…")):
        return text
    return None


def _poem(stanzas: list[list[Line]], title: str | None) -> Poem:
    first = stanzas[0][0].source
    last = stanzas[-1][-1].source
    return Poem(
        source=SourceRef(first.format, first.section_id, first.start_line, last.end_line),
        stanzas=stanzas,
        title=title,
    )


def find_poems(document: Document) -> list[Poem]:
    """Локальная эвристика для демонстрации и приемки входного слоя K1."""
    poems: list[Poem] = []
    for _, section in groupby(document.lines, key=lambda line: line.source.section_id):
        stanzas: list[list[Line]] = []
        title = None
        for is_blank, group in groupby(section, key=lambda line: line.is_blank):
            if is_blank:
                continue
            block = list(group)
            if _looks_like_verse(block):
                stanzas.append(block)
                continue
            if stanzas:
                poems.append(_poem(stanzas, title))
                stanzas = []
            title = _title(block)
        if stanzas:
            poems.append(_poem(stanzas, title))
    return poems
