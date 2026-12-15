from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal


class SourceFormat(StrEnum):
    TXT = "txt"
    DOCX = "docx"
    FB2 = "fb2"
    RAW_TEXT = "raw_text"


class Status(StrEnum):
    OK = "ok"
    NEEDS_INPUT = "needs_input"
    ERROR = "error"


class InputKind(StrEnum):
    POEM = "poem"
    RHYME = "rhyme"
    WORD = "word"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class SourceRef:
    format: SourceFormat
    section_id: str
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class Line:
    source: SourceRef
    text: str
    indent: str = ""
    is_blank: bool = False
    hints: dict[str, str | int | float | bool] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Document:
    source_id: str
    format: SourceFormat
    lines: list[Line]
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PoemMetadata:
    title: str | None = None
    author: str | None = None
    translator: str | None = None
    year: int | None = None


@dataclass(frozen=True, slots=True)
class Poem:
    source: SourceRef
    stanzas: list[list[Line]]
    title: str | None = None
    author: str | None = None
    translator: str | None = None
    year: int | None = None
    line_groups: list[list[SourceRef]] | None = None


@dataclass(frozen=True, slots=True)
class Message:
    code: str
    text: str


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    status: Status
    poems: list[Poem] = field(default_factory=list)
    warnings: list[Message] = field(default_factory=list)
    errors: list[Message] = field(default_factory=list)
    prompt: Message | None = None
    original_text: str | None = None
    recommended_mode: InputKind | None = None


@dataclass(frozen=True, slots=True)
class ReadResult:
    document: Document | None = None
    warnings: list[Message] = field(default_factory=list)
    errors: list[Message] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Fb2Section:
    section_id: str
    order: int
    lines: list[Line]
    metadata: dict[str, object] = field(default_factory=dict)
    candidates: list[Poem] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    max_upload_bytes: int = 16 * 1024 * 1024
    max_unpacked_bytes: int = 64 * 1024 * 1024

    def __post_init__(self) -> None:
        if self.max_upload_bytes <= 0 or self.max_unpacked_bytes <= 0:
            raise ValueError("Лимиты размера должны быть положительными.")


@dataclass(frozen=True, slots=True)
class WordInput:
    original: str
    key: str
    stress_index: int | None = None


@dataclass(frozen=True, slots=True)
class RhymeInput:
    words: list[WordInput]


@dataclass(frozen=True, slots=True)
class QueryResult:
    status: Status
    value: WordInput | RhymeInput | None = None
    candidates: list[WordInput] = field(default_factory=list)
    warnings: list[Message] = field(default_factory=list)
    errors: list[Message] = field(default_factory=list)
    prompt: Message | None = None
    original_text: str | None = None
    recommended_mode: InputKind | None = None


@dataclass(frozen=True, slots=True)
class RequestEvent:
    request_id: str
    kind: Literal["file"] | InputKind
    phase: Literal["started", "finished"]
    filename: str | None = None
    status: Status | None = None
    poem_count: int | None = None
    warnings: tuple[Message, ...] = ()
    errors: tuple[Message, ...] = ()
    prompt: Message | None = None
