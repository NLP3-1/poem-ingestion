"""Deterministic, format-independent poem detection (K2)."""

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import groupby, pairwise
from unicodedata import normalize

from .grammar import analyze_grammar
from .models import Document, Line, Poem, SourceFormat, SourceRef
from .prosody import VerseEvidence, analyze_verse


_WORD = re.compile(r"[^\W\d_]+(?:[-‑][^\W\d_]+)*", re.UNICODE)
_RUSSIAN_WORD = re.compile(r"[А-Яа-яЁё]+(?:[-‑][А-Яа-яЁё]+)*")
_VOWELS = frozenset("аеёиоуыэюя")
_LIST = re.compile(r"^(?:\d+[.)]|[•*]|[-–—])\s+")
_TERMINAL = (".", "!", "?", "…")
_TITLE_STYLES = ("heading", "title", "заголовок", "название")
_VERSE_STYLES = ("verse", "poem", "poetry", "стих")
_PROSE_STYLES = ("prose", "проза")
_STYLE_MARKERS = _TITLE_STYLES + _VERSE_STYLES + _PROSE_STYLES
_SHORT_FRAGMENT_WORDS = 3


class DetectorInputError(ValueError):
    """The upstream adapter violated the internal Document/Line contract."""


@dataclass(frozen=True, slots=True)
class CandidateDiagnostic:
    source: SourceRef
    score: float
    decision: str
    features: dict[str, float]
    reason: str = ""


@dataclass(frozen=True, slots=True)
class PoemDiagnostic:
    source: SourceRef
    score: float


@dataclass(frozen=True, slots=True)
class DetectionReport:
    poems: list[Poem]
    candidates: list[CandidateDiagnostic]
    confidence: list[PoemDiagnostic]


@dataclass(frozen=True, slots=True)
class _Row:
    line: Line
    text: str
    words: int
    ending: str
    indent: int
    terminal: bool
    listed: bool
    title_hint: bool
    verse_hint: bool
    verse_line_hint: bool
    prose_hint: bool
    centered: bool
    russian_words: int
    syllables: int


@dataclass(slots=True)
class _Block:
    rows: list[_Row]
    gap: int
    discontinuous: bool
    score: float
    features: dict[str, float]
    decision: str = "prose"
    reason: str = ""
    prosody: VerseEvidence | None = None

    @property
    def source(self) -> SourceRef:
        return _span(self.rows[0].line, self.rows[-1].line)


def _validated_lines(document: Document) -> Iterator[Line]:
    """Validate as we consume input, without copying the document or its lines."""
    if not isinstance(document, Document):
        raise DetectorInputError("Детектор ожидает объект Document.")
    try:
        SourceFormat(document.format)
    except (ValueError, TypeError) as error:
        raise DetectorInputError("Document.format содержит неизвестный формат источника.") from error
    if not isinstance(document.lines, Sequence) or isinstance(document.lines, (str, bytes, bytearray)):
        raise DetectorInputError("Document.lines должен быть упорядоченной последовательностью Line.")

    last_end: dict[str, int] = {}
    for index, line in enumerate(document.lines, 1):
        prefix = f"Document.lines[{index - 1}]"
        if not isinstance(line, Line):
            raise DetectorInputError(f"{prefix}: ожидается объект Line.")
        if not isinstance(line.source, SourceRef):
            raise DetectorInputError(f"{prefix}.source: ожидается объект SourceRef.")
        ref = line.source
        if ref.format != document.format:
            raise DetectorInputError(f"{prefix}.source.format: не совпадает с Document.format.")
        if not isinstance(ref.section_id, str) or not ref.section_id.strip():
            raise DetectorInputError(f"{prefix}.source.section_id: ожидается непустой идентификатор области.")
        if (type(ref.start_line) is not int or type(ref.end_line) is not int
                or not 1 <= ref.start_line <= ref.end_line):
            raise DetectorInputError(f"{prefix}.source: ожидаются целые границы 1 <= start_line <= end_line.")
        if ref.start_line <= last_end.get(ref.section_id, 0):
            raise DetectorInputError(f"{prefix}.source: координаты пересекаются или нарушают порядок строк области.")
        last_end[ref.section_id] = ref.end_line
        if not isinstance(line.text, str) or "\r" in line.text or "\n" in line.text:
            raise DetectorInputError(f"{prefix}.text: ожидается одна строка без CR/LF.")
        if not isinstance(line.indent, str) or "\r" in line.indent or "\n" in line.indent:
            raise DetectorInputError(f"{prefix}.indent: ожидается строка отступа без CR/LF.")
        if not isinstance(line.is_blank, bool):
            raise DetectorInputError(f"{prefix}.is_blank: ожидается bool.")
        if line.is_blank and line.text.strip():
            raise DetectorInputError(f"{prefix}.is_blank: непустая строка помечена как пустая.")
        if not isinstance(line.hints, dict) or any(
            not isinstance(key, str) or not isinstance(value, (str, int, float, bool))
            for key, value in line.hints.items()
        ):
            raise DetectorInputError(f"{prefix}.hints: ожидается словарь строковых ключей и скалярных значений.")
        yield line


def _span(first: Line, last: Line) -> SourceRef:
    return SourceRef(first.source.format, first.source.section_id,
                     first.source.start_line, last.source.end_line)


def _row(line: Line) -> _Row:
    text = line.text.strip()
    # Keep accent marks for ruTS and the original Line, but not for word counts.
    lexical_text = normalize("NFC", text).replace("\u0301", "")
    count = 0
    russian_words = 0
    ending = ""
    for match in _WORD.finditer(lexical_text):
        count += 1
        ending = match.group().casefold()
        russian_words += bool(_RUSSIAN_WORD.fullmatch(match.group()))
    hints = line.hints
    style = str(hints.get("style", "")).casefold()
    base_styles = hints.get("base_styles")
    if isinstance(base_styles, str) and not any(marker in style for marker in _STYLE_MARKERS):
        style = next(
            (name for name in base_styles.casefold().splitlines()
             if any(marker in name for marker in _STYLE_MARKERS)),
            "",
        )
    tag = str(hints.get("tag", "")).casefold().rsplit("}", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    title_hint = (hints.get("is_title") is True or hints.get("title") is True
                  or tag == "title" or any(value in style for value in _TITLE_STYLES))
    verse_line_hint = hints.get("is_verse") is True or any(value in style for value in _VERSE_STYLES)
    # FB2 tags are structural evidence and may contain either verse or prose.
    verse_hint = verse_line_hint or tag in {"v", "stanza", "poem"} or hints.get("is_poem") is True
    prose_hint = hints.get("is_prose") is True or any(value in style for value in _PROSE_STYLES)
    indent = line.indent or line.text[:len(line.text) - len(line.text.lstrip(" \t"))]
    return _Row(line, text, count, ending, len(indent.expandtabs(4)),
                text.rstrip('»”\"\')]').endswith(_TERMINAL), bool(_LIST.match(text)),
                title_hint, verse_hint, verse_line_hint, prose_hint,
                str(hints.get("alignment", "")).casefold() in {"center", "centre", "centered"},
                russian_words,
                sum(character in _VOWELS for character in lexical_text.casefold()))


def _stairs(rows: list[_Row]) -> bool:
    """An increasing indentation with a short fragment, not just indented text."""
    return any(right.indent > left.indent and (left.words <= _SHORT_FRAGMENT_WORDS or right.words <= _SHORT_FRAGMENT_WORDS)
               for left, right in pairwise(rows))


def _features(rows: list[_Row]) -> tuple[dict[str, float], VerseEvidence | None]:
    """Measure observed properties; do not combine them into a weighted score."""
    n = len(rows)
    lengths = [row.words for row in rows]
    mean = sum(lengths) / n
    russian_words = sum(row.russian_words for row in rows)
    syllables = [row.syllables for row in rows if row.russian_words]
    mean_syllables = sum(syllables) / len(syllables) if syllables else 0.0
    regularity = (1 / (1 + sum(abs(value - mean_syllables) for value in syllables) / len(syllables))
                  if len(syllables) > 1 else 0.0)
    endings = Counter(row.ending[-3:] for row in rows if len(row.ending) >= 3)
    distinct: dict[str, set[str]] = {}
    for row in rows:
        if len(row.ending) >= 3:
            distinct.setdefault(row.ending[-3:], set()).add(row.ending)
    rhyme = sum(count for suffix, count in endings.items() if len(distinct[suffix]) > 1) / n
    features = {
        "line_count": float(n),
        "uppercase": sum(row.text[0].isupper() for row in rows) / n,
        "lowercase": sum(row.text[0].islower() for row in rows) / n,
        "length_uniformity": (1 - min(1.0, sum(abs(size - mean) for size in lengths) / (n * max(mean, 1))))
                             if n > 1 else 0.0,
        "ending_similarity": rhyme,
        "verse_hint": sum(row.verse_hint for row in rows) / n,
        "explicit_verse": sum(row.verse_line_hint for row in rows) / n,
        "staircase": float(_stairs(rows)),
        "sentence_endings": sum(row.terminal for row in rows) / n,
        "list_or_dialogue": sum(row.listed for row in rows) / n,
        "prose_hint": sum(row.prose_hint for row in rows) / n,
        "nonword_lines": sum(size == 0 for size in lengths) / n,
        "mean_words": mean,
        "min_words": float(min(lengths)),
        "max_words": float(max(lengths)),
        "russian_word_coverage": russian_words / max(1, sum(lengths)),
        "isolated_word_ratio": sum(row.words == 1 for row in rows) / n,
        "mean_syllables": mean_syllables,
        "syllable_regularity": regularity,
        "lowercase_sentence_continuation": sum(not left.terminal and right.text[0].islower()
                                                 for left, right in pairwise(rows)) / max(1, n - 1),
        "has_meter": 0.0,
        "meter_regularity": 0.0,
        "rhyme_ratio": 0.0,
        "is_enumeration": 0.0,
    }
    # Single lines and bare one-word lists cannot independently establish meter.
    # Avoid dictionary work on explicitly formatted prose or lists as well.
    prosody = None
    if (n >= 2 and russian_words and 2 * russian_words >= sum(lengths)
            and sum(lengths) >= 2 * n and not features["list_or_dialogue"]
            and not features["prose_hint"] and not all(row.title_hint for row in rows)):
        prosody = analyze_verse("\n".join(row.text for row in rows))
        features.update(has_meter=float(prosody.meter is not None),
                        meter_regularity=prosody.meter_regularity,
                        rhyme_ratio=prosody.rhyme_ratio)
    return features, prosody


def _classify(rows: list[_Row], features: dict[str, float],
              prosody: VerseEvidence | None) -> tuple[str, str]:
    """Ordered, interpretable rules; ambiguous pieces are resolved by context."""
    n = len(rows)
    if all(row.title_hint for row in rows):
        return "title", "explicit_title"
    if any(row.prose_hint for row in rows):
        return "prose", "explicit_prose"
    if not any(row.words for row in rows):
        return "prose", "no_words"
    if all(row.verse_line_hint for row in rows):
        return "verse", "explicit_verse"
    if n == 1:
        return "prose", "isolated_line"
    if sum(row.listed for row in rows) * 2 >= n:
        return "prose", "list_or_dialogue"
    if features["staircase"]:
        return "verse", "staircase_layout"
    # A sequence of one-word fragments can be genuine word-by-word free verse.
    # Nominal enumerations and connected grammatical phrases are different cases.
    if sum(row.words <= 1 for row in rows) * 2 >= n:
        if all(row.russian_words == row.words for row in rows):
            grammar = analyze_grammar(" ".join(row.text for row in rows))
            if grammar.connected_phrase:
                return "verse", "connected_word_by_word_verse"
            if (n == 2 and all(row.words == 1 for row in rows)
                    and not rows[0].terminal and grammar.subject_verb_pair):
                source_format = rows[0].line.source.format
                if source_format == SourceFormat.RAW_TEXT or (
                    source_format == SourceFormat.FB2 and features["verse_hint"] == 1.0
                ):
                    return "verse", "short_couplet"
        features["is_enumeration"] = 1.0
        return "prose", "enumeration"
    if prosody is not None:
        has_consistent_meter = (prosody.meter is not None
                                and (2 * prosody.dominant_feet_lines > prosody.lines
                                     or features["uppercase"] == 1.0))
        if has_consistent_meter:
            return "verse", "regular_meter"
        if prosody.rhymed_lines and 2 * len(prosody.rhymed_lines) >= prosody.lines:
            return "verse", "phonetic_rhyme"
    # Deliberate verse lineation: repeated capitals at line beginnings despite
    # unfinished sentences, or a wholly lowercase layout with comparable lines.
    # A single sentence wrapping from uppercase to lowercase is weaker evidence.
    if (features["uppercase"] == 1.0
            and sum(not row.terminal for row in rows) * 2 >= n):
        return "verse", "capitalized_verse_lineation"
    if (features["lowercase"] == 1.0 and all(not row.terminal for row in rows[:-1])
            and min(row.words for row in rows) > 1
            and max(row.words for row in rows) <= 2 * min(row.words for row in rows)):
        return "verse", "lowercase_free_verse_lineation"
    if features["lowercase_sentence_continuation"]:
        return "prose", "continuous_prose_or_ambiguous_lineation"
    return "prose", "insufficient_verse_evidence"


def _make_block(rows: list[_Row], gap: int, discontinuous: bool) -> _Block:
    features, prosody = _features(rows)
    decision, reason = _classify(rows, features, prosody)
    # Compatibility field for downstream diagnostics: direct rule support is a
    # binary indicator, not an estimated probability or classification threshold.
    return _Block(rows, gap, discontinuous, float(decision == "verse"),
                  features, decision, reason, prosody)


def _prose_boundary(left: _Row, right: _Row) -> bool:
    if left.prose_hint != right.prose_hint:
        return True
    # A conspicuously long, complete prose sentence next to a much shorter
    # verse line. Do not penalize long lines uniformly or indented fragments.
    if left.verse_hint or right.verse_hint or left.indent or right.indent:
        return False
    return any(long.terminal and long.words > 2 * max(short.words, 1)
               for long, short in ((left, right), (right, left)))


def _rhymed_region(block: _Block) -> Iterator[_Block]:
    """Recover a rhymed, metrical island inside unmarked prose.

    Require at least four rhymed lines, complete surrounding prose sentences and an
    independently recognized core. Do not cut the edges of a metrical poem.
    """
    evidence = block.prosody
    rows = block.rows
    if (evidence is None or evidence.meter is not None or evidence.lines != len(rows)
            or len(evidence.rhymed_lines) < 4):
        yield block
        return
    start, stop = evidence.rhymed_lines[0], evidence.rhymed_lines[-1] + 1
    outside = rows[:start] + rows[stop:]
    if not outside or any(not row.terminal or row.verse_hint or row.indent for row in outside):
        yield block
        return
    core = _make_block(rows[start:stop], block.gap if not start else 0,
                       block.discontinuous if not start else False)
    if (core.decision != "verse" or core.prosody is None or core.prosody.meter is None):
        yield block
        return
    before = _make_block(rows[:start], block.gap, block.discontinuous) if start else None
    after = _make_block(rows[stop:], 0, False) if stop < len(rows) else None
    if any(part.decision != "prose" for part in (before, after) if part is not None):
        yield block
        return
    if before:
        yield before
    core.reason = "metrical_rhymed_region"
    yield core
    if after:
        yield after


def _content_blocks(rows: list[_Row], gap: int, discontinuous: bool) -> Iterator[_Block]:
    if all(row.title_hint for row in rows):
        yield _make_block(rows, gap, discontinuous)
        return

    # A single long line surrounded by several shorter verse lines is not
    # automatically a prose boundary. A long opening/closing paragraph can be.
    protected = {i for i in range(2, len(rows) - 2)
                 if rows[i].words > max(rows[i - 1].words, rows[i + 1].words)
                 and _prose_boundary(rows[i - 1], rows[i])
                 and _prose_boundary(rows[i], rows[i + 1])}
    starts = [0]
    for i, (left, right) in enumerate(pairwise(rows), 1):
        if i not in protected and i - 1 not in protected and _prose_boundary(left, right):
            starts.append(i)
    starts.append(len(rows))
    for start, end in pairwise(starts):
        segment = rows[start:end]
        segment_gap = gap if start == 0 else 0
        segment_discontinuous = discontinuous if start == 0 else False
        first = segment[0]
        # With no blank separator, a nominal heading requires independent
        # structural evidence. Do not discard an isolated opening word or verb.
        if len(segment) >= 3 and not first.title_hint and not first.verse_hint and (
            (first.words > 1 or first.centered) and (not first.indent or first.centered)
            and first.text[0].isupper() and not first.listed and not first.prose_hint
            and not first.text.endswith((*_TERMINAL, ",", ";", ":"))
            and sum(first.words < row.words for row in segment[1:]) * 2 > len(segment) - 1
            and first.russian_words == first.words and analyze_grammar(first.text).nominal_phrase
        ):
            body = _make_block(segment[1:], 0, False)
            if body.decision == "verse":
                heading = _make_block(segment[:1], segment_gap, segment_discontinuous)
                heading.decision = "title"
                heading.reason = "inline_nominal_title"
                yield heading
                yield body
                continue
        yield from _rhymed_region(_make_block(segment, segment_gap, segment_discontinuous))


def _blocks(lines: Iterable[Line]) -> Iterator[_Block]:
    rows: list[_Row] = []
    gap = 0
    block_gap = 0
    discontinuous = False
    block_discontinuous = False
    last_end: int | None = None
    for line in lines:
        if last_end is not None and line.source.start_line != last_end + 1:
            if rows:
                yield from _content_blocks(rows, block_gap, block_discontinuous)
                rows = []
            discontinuous = True
        last_end = line.source.end_line
        if line.is_blank or not line.text.strip():
            if rows:
                yield from _content_blocks(rows, block_gap, block_discontinuous)
                rows = []
            gap += 1
            continue
        row = _row(line)
        if rows and (row.title_hint != rows[-1].title_hint or row.prose_hint != rows[-1].prose_hint
                     or row.verse_line_hint != rows[-1].verse_line_hint):
            yield from _content_blocks(rows, block_gap, block_discontinuous)
            rows = []
        if not rows:
            block_gap = gap
            gap = 0
            block_discontinuous = discontinuous
            discontinuous = False
        rows.append(row)
    if rows:
        yield from _content_blocks(rows, block_gap, block_discontinuous)


def _merge_staircase_runs(blocks: Iterable[_Block]) -> Iterator[_Block]:
    """Keep chains of separately spaced, increasing staircase fragments intact."""
    run: list[_Block] = []
    prior: _Block | None = None

    def flush() -> Iterator[_Block]:
        candidate_run = run
        if len(run) >= 3 and _title(run[0]) is not None and not (
            prior is not None and run[0].gap == 1 and not run[0].discontinuous and _title(prior) is not None
        ):
            # Do not consume a likely heading just because the next short line
            # is indented. A preceding heading is separate evidence that the
            # first block of the run belongs to the staircase body.
            yield run[0]
            candidate_run = run[1:]
        if len(candidate_run) >= 3:
            rows = [row for block in candidate_run for row in block.rows]
            merged = _make_block(rows, candidate_run[0].gap, candidate_run[0].discontinuous)
            if merged.decision == "verse":
                yield merged
                return
        yield from candidate_run

    for block in blocks:
        if run:
            previous = run[-1]
            last, first = previous.rows[-1], block.rows[0]
            continuation = (block.gap == 1 and not block.discontinuous
                            and previous.decision != "title" and block.decision != "title"
                            and not previous.features["prose_hint"] and not block.features["prose_hint"]
                            and not previous.features["list_or_dialogue"] and not block.features["list_or_dialogue"]
                            and not last.terminal and first.indent > last.indent
                            and (last.words <= _SHORT_FRAGMENT_WORDS or first.words <= _SHORT_FRAGMENT_WORDS))
            if not continuation:
                for item in flush():
                    yield item
                    prior = item
                run = []
        run.append(block)
    if run:
        yield from flush()


def _context(blocks: Iterable[_Block]) -> Iterator[tuple[_Block, _Block | None, _Block | None]]:
    """Look ahead two candidates to recognize a title before a staircase fragment."""
    iterator = iter(blocks)
    current = next(iterator, None)
    following = next(iterator, None)
    while current is not None:
        after = next(iterator, None)
        yield current, following, after
        current, following = following, after


def _title(block: _Block) -> str | None:
    if block.decision == "title":
        return "\n".join(row.text for row in block.rows)
    if block.decision != "prose":
        return None
    row = block.rows[0]
    if (not row.words or any(item.prose_hint or item.listed or (item.indent and not item.centered)
                             for item in block.rows)
            or not (row.text[0].isupper() or row.centered)):
        return None
    if len(block.rows) == 1:
        # A standalone heading can have any length. Centered headings may end
        # in punctuation; unformatted complete statements are not inferred titles.
        return row.text if row.centered or not row.text.endswith((*_TERMINAL, ",", ";", ":")) else None
    if all(item.centered for item in block.rows):
        return "\n".join(item.text for item in block.rows)
    if (all(not item.terminal for item in block.rows[:-1])
            and all(item.text[0].islower() for item in block.rows[1:])
            and block.rows[-1].text.endswith("?")):
        # Wrapped question-like title immediately before confirmed verse.
        return "\n".join(item.text for item in block.rows)
    return None


def _fragment(block: _Block, neighbor: _Block, *, before: bool) -> bool:
    """A short indented continuation can survive an otherwise ambiguous block."""
    if block.decision != "prose" or neighbor.decision not in {"verse", "staircase_continuation"}:
        return False
    if (block.features["mean_words"] > _SHORT_FRAGMENT_WORDS or block.features["list_or_dialogue"]
            or block.features["prose_hint"]):
        return False
    first, second = (block, neighbor) if before else (neighbor, block)
    if second.gap != 1 or second.discontinuous:
        return False
    left, right = first.rows[-1], second.rows[0]
    return bool(right.indent > left.indent and not left.terminal and
                (block.rows[0].indent or neighbor.features["staircase"]))


def _related(previous: _Block, current: _Block) -> bool:
    if current.gap != 1 or current.discontinuous:
        return False
    if (previous.decision == "staircase_continuation" or previous.features["staircase"]
            or current.features["staircase"]):
        return True
    if previous.prosody and current.prosody and previous.prosody.meter and current.prosody.meter:
        return previous.prosody.meter == current.prosody.meter
    if previous.features["verse_hint"] and current.features["verse_hint"]:
        return True
    if not previous.rows[-1].terminal:
        return True
    # Where no meter is available, prefer compatible line-length ranges.
    return max(previous.features["min_words"], current.features["min_words"]) <= min(
        previous.features["max_words"], current.features["max_words"])


def _line_groups(stanzas: list[list[_Row]]) -> list[list[SourceRef]] | None:
    if not any(_stairs(stanza) for stanza in stanzas):
        return None
    groups: list[list[SourceRef]] = []
    for stanza in stanzas:
        group: list[SourceRef] = []
        previous: _Row | None = None
        for row in stanza:
            continuation = previous is not None and not previous.terminal and row.indent > previous.indent and (
                previous.words <= _SHORT_FRAGMENT_WORDS or row.words <= _SHORT_FRAGMENT_WORDS
            )
            if not continuation and group:
                groups.append(group)
                group = []
            group.append(row.line.source)
            previous = row
        if group:
            groups.append(group)
    return groups


def _detect(document: Document, *, diagnostics: bool) -> DetectionReport:
    poems: list[Poem] = []
    decisions: list[CandidateDiagnostic] = []
    confidence: list[PoemDiagnostic] = []
    for _, section in groupby(_validated_lines(document), key=lambda line: (line.source.format, line.source.section_id)):
        stanzas: list[list[_Row]] = []
        title: str | None = None
        previous: _Block | None = None
        pending: _Block | None = None
        score_total = 0.0
        score_weight = 0

        def contribute(block: _Block) -> None:
            nonlocal score_total, score_weight
            if diagnostics:
                score_total += block.score * len(block.rows)
                score_weight += len(block.rows)

        def finish() -> None:
            nonlocal stanzas, title, previous, score_total, score_weight
            if stanzas:
                poems.append(Poem(
                    source=_span(stanzas[0][0].line, stanzas[-1][-1].line),
                    stanzas=[[row.line for row in stanza] for stanza in stanzas],
                    title=title,
                    line_groups=_line_groups(stanzas),
                ))
                if diagnostics:
                    confidence.append(PoemDiagnostic(poems[-1].source, score_total / score_weight))
            stanzas = []
            title = None
            previous = None
            score_total = 0.0
            score_weight = 0

        blocks = _merge_staircase_runs(_blocks(section))
        for block, following, after in _context(blocks):
            next_is_poem = following is not None and not following.discontinuous and (
                following.decision == "verse"
                or (after is not None and _fragment(following, after, before=True))
            )
            inferred_title = _title(block) if following is not None and next_is_poem and (
                following.gap == 1 or block.decision == "title"
            ) else None
            if stanzas and previous is not None and _fragment(block, previous, before=False):
                stanzas[-1].extend(block.rows)
                block.decision = "staircase_continuation"
                block.reason = "contextual_staircase_continuation"
                previous = block
                contribute(block)
            elif inferred_title is not None:
                finish()
                pending = None
                title = inferred_title
                block.decision = "title"
                if block.reason not in {"explicit_title", "inline_nominal_title"}:
                    block.reason = "contextual_title"
            elif following is not None and _fragment(block, following, before=True):
                if stanzas:
                    finish()
                pending = block
                block.decision = "staircase_continuation"
                block.reason = "contextual_staircase_continuation"
            elif block.decision == "verse":
                if stanzas and previous is not None and not _related(previous, block):
                    finish()
                if pending is not None:
                    stanzas.append(pending.rows + block.rows)
                    contribute(pending)
                    pending = None
                else:
                    stanzas.append(block.rows)
                previous = block
                contribute(block)
            else:
                finish()
                pending = None
            if diagnostics:
                decisions.append(CandidateDiagnostic(block.source, block.score, block.decision,
                                                     block.features, block.reason))
        finish()
    return DetectionReport(poems, decisions, confidence)


def find_poems(document: Document) -> list[Poem]:
    """K2 with structural and prosodic features."""
    return _detect(document, diagnostics=False).poems


def analyze_document(document: Document) -> DetectionReport:
    """Same detection with rule-support indicators and feature diagnostics."""
    return _detect(document, diagnostics=True)
