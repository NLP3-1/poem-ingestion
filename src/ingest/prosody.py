"""Russian verse-meter and rhyme analysis backed by ruTS."""

import re
from dataclasses import dataclass
from functools import lru_cache
from math import isfinite


_WORD = re.compile(r"[А-Яа-яЁё]+(?:[-‑][А-Яа-яЁё]+)*")


class ProsodyUnavailable(RuntimeError):
    """The verse analysis library or its stress dictionary cannot be loaded."""


@dataclass(frozen=True, slots=True)
class VerseEvidence:
    meter: str | None
    meter_regularity: float
    rhyme_ratio: float
    feet: int | None = None
    lines: int = 0
    rhymed_lines: tuple[int, ...] = ()
    dominant_feet_lines: int = 0


@lru_cache(maxsize=1)
def _stress_dictionary():
    try:
        from ruts.datasets import StressDict
    except ImportError as error:
        raise ProsodyUnavailable("Не удалось загрузить ruTS. Установите зависимости проекта.") from error
    return StressDict()


def _analyze(text: str) -> VerseEvidence:
    try:
        from ruts import VerseStats
    except ImportError as error:
        raise ProsodyUnavailable("Не удалось загрузить ruTS. Установите зависимости проекта.") from error
    try:
        stats = VerseStats(text, stress_dict=_stress_dictionary())
    except OSError as error:
        raise ProsodyUnavailable(
            "Недоступен словарь ударений ruTS. Выполните: "
            'python -c "from ruts.datasets import StressDict; StressDict().download()"'
        ) from error
    regularity = 0.0
    if stats.meter is not None and stats.c_feet and isfinite(stats.p_deviations):
        feet_consistency = max(stats.c_feet.values()) / sum(stats.c_feet.values())
        regularity = (1 - stats.p_deviations) * feet_consistency
    # ruTS can rhyme a word with an identical repetition. Count only groups
    # with at least two distinct final words; a repeated word is not evidence.
    rhymed_lines: list[int] = []
    total_lines = 0
    for stanza, scheme in zip(stats.stanzas, stats.rhyme_schemes, strict=True):
        positions: dict[str, list[int]] = {}
        endings: dict[str, set[str]] = {}
        for index, (line, label) in enumerate(zip(stanza, scheme, strict=True)):
            if label == "-":
                continue
            words = _WORD.findall(line.replace("\u0301", "").casefold())
            if words:
                positions.setdefault(label, []).append(total_lines + index)
                endings.setdefault(label, set()).add(words[-1])
        rhymed_lines.extend(index for label, indices in positions.items()
                            if len(endings[label]) > 1 for index in indices)
        total_lines += len(stanza)
    rhyme_ratio = len(rhymed_lines) / total_lines if total_lines else 0.0
    return VerseEvidence(stats.meter, regularity, rhyme_ratio, stats.n_feet,
                         total_lines, tuple(sorted(rhymed_lines)),
                         max(stats.c_feet.values(), default=0))


# Cache only short candidates; never retain an entire book as a cache key.
_cached_analyze = lru_cache(maxsize=512)(_analyze)


def analyze_verse(text: str) -> VerseEvidence:
    return _cached_analyze(text) if len(text) <= 4096 else _analyze(text)
