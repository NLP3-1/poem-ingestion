"""Narrow grammatical checks using ruMorph, already distributed with ruTS."""

import re
from dataclasses import dataclass
from functools import lru_cache

from .prosody import ProsodyUnavailable


_WORD = re.compile(r"[А-Яа-яЁё]+(?:[-‑][А-Яа-яЁё]+)*")


@dataclass(frozen=True, slots=True)
class GrammarEvidence:
    nominal_phrase: bool
    connected_phrase: bool
    subject_verb_pair: bool = False


@lru_cache(maxsize=1)
def _analyzer():
    try:
        from rumorph import Analyzer

        return Analyzer()
    except (ImportError, OSError) as error:
        raise ProsodyUnavailable("Не удалось загрузить ruMorph. Установите зависимости проекта.") from error


@lru_cache(maxsize=512)
def _analyze(words: tuple[str, ...]) -> GrammarEvidence:
    positions = [analyses[0].pos if analyses else "" for analyses in _analyzer().analyze_sentence(words)]
    nominal = {"NOUN", "PROPN", "ADJ", "NUM", "ADP", "DET", "CCONJ", "SCONJ", "PART"}
    return GrammarEvidence(
        bool({"NOUN", "PROPN"} & set(positions)) and all(pos in nominal for pos in positions),
        bool({"VERB", "AUX"} & set(positions)) and bool({"PRON", "ADP", "SCONJ", "CCONJ"} & set(positions)),
        len(positions) == 2 and positions[0] in {"NOUN", "PROPN", "PRON"} and positions[1] in {"VERB", "AUX"},
    )


def analyze_grammar(text: str) -> GrammarEvidence:
    words = tuple(_WORD.findall(text.replace("\u0301", "").casefold()))
    if not words:
        return GrammarEvidence(False, False)
    # Avoid caching entire long passages. The checks are used only on short fragments.
    return _analyze(words) if len(text) <= 4096 else _analyze.__wrapped__(words)
