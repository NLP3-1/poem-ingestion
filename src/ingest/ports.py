from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Protocol

from .models import (
    ArchiveLimits,
    Document,
    ExtractionResult,
    Fb2Section,
    InputKind,
    Message,
    Poem,
    PoemMetadata,
    QueryResult,
    ReadResult,
    RequestEvent,
)


Detector = Callable[[Document], list[Poem]]
DocumentReader = Callable[[Path], ReadResult]
Fb2Reader = Callable[[Path, ArchiveLimits], Iterator[Fb2Section]]
Fb2Extractor = Callable[[Iterable[Fb2Section], Detector], ExtractionResult]
PoemSubmitter = Callable[[str, Detector, PoemMetadata | None], ExtractionResult]
InputClassifier = Callable[[str], InputKind]
WordLookup = Callable[[str], bool]
RequestRecorder = Callable[[RequestEvent], None]


class RhymeSubmitter(Protocol):
    def __call__(self, text: str, /, *, confirmed: bool = False) -> QueryResult: ...


class WordSubmitter(Protocol):
    def __call__(
        self, text: str, lookup_word: WordLookup, /, *, confirmed: bool = False
    ) -> QueryResult: ...


class ReadError(Exception):
    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.diagnostic = Message(code, text)


class WordLookupUnavailable(Exception):
    """Словарь временно недоступен."""
