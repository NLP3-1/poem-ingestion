import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal
from uuid import uuid4

from . import docx_reader, fb2_fallback, fb2_reader, paste, queries
from .detector import find_poems
from .file_validation import validate_upload
from .models import (
    ArchiveLimits,
    ExtractionResult,
    InputKind,
    Message,
    PoemMetadata,
    QueryResult,
    ReadResult,
    RequestEvent,
    SourceFormat,
    Status,
)
from .ports import (
    Detector,
    DocumentReader,
    Fb2Extractor,
    Fb2Reader,
    InputClassifier,
    PoemSubmitter,
    ReadError,
    RequestRecorder,
    RhymeSubmitter,
    WordLookup,
    WordLookupUnavailable,
    WordSubmitter,
)
from .txt import read_txt


_LOGGER = logging.getLogger(__name__)


def _ignore_event(_event: RequestEvent) -> None:
    """Локальная заглушка учета запросов."""


@dataclass(frozen=True, slots=True, kw_only=True)
class IngestService:
    limits: ArchiveLimits = field(default_factory=ArchiveLimits)
    detector: Detector = find_poems
    read_docx: DocumentReader | None = docx_reader.read_docx
    read_fb2: Fb2Reader | None = fb2_reader.read_fb2
    extract_fb2: Fb2Extractor | None = fb2_fallback.extract_fb2
    submit_poem: PoemSubmitter | None = paste.submit_poem
    classify_input: InputClassifier | None = paste.classify_input
    submit_rhyme: RhymeSubmitter | None = queries.submit_rhyme
    submit_word: WordSubmitter | None = queries.submit_word
    lookup_word: WordLookup | None = None
    record_event: RequestRecorder = _ignore_event

    def extract_poems_from_file(self, path: str | Path) -> ExtractionResult:
        file = Path(path)
        request = self._start_request("file", filename=file.name)
        try:
            result = self._dispatch_file(file)
        except Exception as error:
            message = _request_error(error, request.request_id)
            result = ExtractionResult(Status.ERROR, errors=[message])
        self._finish_request(request, result)
        return result

    def submit_text(
        self,
        text: str,
        mode: InputKind,
        *,
        metadata: PoemMetadata | None = None,
        confirmed: bool = False,
    ) -> ExtractionResult | QueryResult:
        request = self._start_request(mode)
        try:
            result = self._dispatch_text(text, mode, metadata, confirmed)
        except Exception as error:
            message = _request_error(error, request.request_id)
            result_type = ExtractionResult if mode == InputKind.POEM else QueryResult
            result = result_type(Status.ERROR, errors=[message], original_text=text)
        self._finish_request(request, result)
        return result

    def _dispatch_file(self, path: Path) -> ExtractionResult:
        file_format = validate_upload(path, self.limits)
        if file_format == SourceFormat.TXT:
            return self._detect(read_txt(path, max_upload_bytes=self.limits.max_upload_bytes))
        if file_format == SourceFormat.DOCX:
            if self.read_docx is None:
                raise _handler_unavailable("DOCX")
            return self._detect(self.read_docx(path))

        if self.read_fb2 is None or self.extract_fb2 is None:
            raise _handler_unavailable("FB2")
        sections = self.read_fb2(path, self.limits)
        try:
            return self.extract_fb2(sections, self.detector)
        finally:
            close = getattr(sections, "close", None)
            if callable(close):
                close()

    def _detect(self, result: ReadResult) -> ExtractionResult:
        if result.errors or result.document is None:
            errors = result.errors or [
                Message("read_failed", "Не удалось прочитать документ. Загрузите исправную копию.")
            ]
            return ExtractionResult(Status.ERROR, warnings=result.warnings, errors=errors)
        return ExtractionResult(Status.OK, poems=self.detector(result.document), warnings=result.warnings)

    def _dispatch_text(
        self, text: str, mode: InputKind, metadata: PoemMetadata | None, confirmed: bool
    ) -> ExtractionResult | QueryResult:
        result: ExtractionResult | QueryResult
        if mode == InputKind.POEM:
            if self.submit_poem is None:
                raise _handler_unavailable("ввода стихотворения")
            result = self.submit_poem(text, self.detector, metadata)
        elif mode == InputKind.RHYME:
            if self.submit_rhyme is None:
                raise _handler_unavailable("ввода рифмы")
            result = self.submit_rhyme(text, confirmed=confirmed)
        elif mode == InputKind.WORD:
            if self.submit_word is None or self.lookup_word is None:
                raise _handler_unavailable("ввода слова")
            result = self.submit_word(text, self.lookup_word, confirmed=confirmed)
        else:
            return QueryResult(
                Status.NEEDS_INPUT,
                prompt=Message("choose_mode", "Выберите режим: стихотворение, рифма или слово."),
                original_text=text,
            )

        if result.status != Status.NEEDS_INPUT:
            return result
        suggested = result.recommended_mode
        confirms_values = isinstance(result, QueryResult) and bool(result.candidates)
        if suggested is None and self.classify_input is not None and not confirms_values:
            classified = self.classify_input(text)
            if classified not in (InputKind.UNKNOWN, mode):
                suggested = classified
        return replace(result, original_text=text, recommended_mode=suggested)

    def _start_request(self, kind: Literal["file"] | InputKind, filename: str | None = None) -> RequestEvent:
        request = RequestEvent(uuid4().hex, kind, "started", filename=filename)
        self.record_event(request)
        return request

    def _finish_request(self, request: RequestEvent, result: ExtractionResult | QueryResult) -> None:
        poem_count = None
        if isinstance(result, ExtractionResult) and result.status == Status.OK:
            poem_count = len(result.poems)
        self.record_event(replace(
            request,
            phase="finished",
            status=result.status,
            poem_count=poem_count,
            warnings=tuple(result.warnings),
            errors=tuple(result.errors),
            prompt=result.prompt,
        ))


def _request_error(error: Exception, request_id: str) -> Message:
    if isinstance(error, ReadError):
        return error.diagnostic
    if isinstance(error, WordLookupUnavailable):
        return Message("dictionary_unavailable", "Словарь временно недоступен. Повторите запрос позже.")
    _LOGGER.exception("Не удалось обработать запрос %s", request_id)
    return Message("processing_failed", "Не удалось завершить обработку. Повторите запрос позже.")


def _handler_unavailable(name: str) -> ReadError:
    return ReadError("handler_unavailable", f"Обработчик {name} пока не подключен. Повторите запрос после подключения.")


def extract_poems_from_file(path: str | Path) -> ExtractionResult:
    return IngestService().extract_poems_from_file(path)
