from ingest import IngestService
from ingest.models import (
    ExtractionResult,
    InputKind,
    Message,
    PoemMetadata,
    QueryResult,
    RhymeInput,
    Status,
    WordInput,
)
from ingest.ports import WordLookupUnavailable


def test_poem_mode_passes_exact_input_metadata_and_detector():
    raw_text = "Тихо вечер догорает,\r\n\tСад укрылся между строк."
    info = PoemMetadata(title="Вечер")
    events = []

    def detector(_document):
        return []

    def paste(text, find_poems, metadata):
        assert text == raw_text
        assert find_poems is detector
        assert metadata == info
        return ExtractionResult(Status.NEEDS_INPUT, prompt=Message("one_poem", "Вставьте одно стихотворение."))

    service = IngestService(submit_poem=paste, detector=detector, record_event=events.append)
    result = service.submit_text(raw_text, InputKind.POEM, metadata=info)

    assert isinstance(result, ExtractionResult)
    assert result.status == Status.NEEDS_INPUT
    assert result.original_text == raw_text
    assert events[-1].kind == InputKind.POEM
    assert events[-1].prompt == result.prompt


def test_rhyme_confirmation_is_passed_to_chosen_handler():
    words = [WordInput("Москва", "москва"), WordInput("тоска", "тоска")]

    def rhyme(text, *, confirmed=False):
        assert text == "Москва — тоска"
        if confirmed:
            return QueryResult(Status.OK, value=RhymeInput(words))
        return QueryResult(Status.NEEDS_INPUT, candidates=words[:1], prompt=Message("confirm", "Подтвердите «Москва»."))

    service = IngestService(submit_rhyme=rhyme, classify_input=lambda _: InputKind.POEM)
    first = service.submit_text("Москва — тоска", InputKind.RHYME)
    assert isinstance(first, QueryResult)
    assert first.status == Status.NEEDS_INPUT
    assert first.candidates == words[:1]
    assert first.original_text == "Москва — тоска"
    assert first.recommended_mode is None

    second = service.submit_text(first.original_text, InputKind.RHYME, confirmed=True)
    assert isinstance(second, QueryResult)
    assert second.status == Status.OK
    assert second.value == RhymeInput(words)


def test_classifier_suggests_mode_without_calling_different_handler():
    text = "Ветер листья поднимает,\nСад укрылся между строк."
    calls = []

    def rhyme(raw_text, *, confirmed=False):
        calls.append(("rhyme", raw_text))
        return QueryResult(Status.NEEDS_INPUT, prompt=Message("try_poem", "Проверьте режим ввода."))

    def classify(raw_text):
        calls.append(("classify", raw_text))
        return InputKind.POEM

    result = IngestService(submit_rhyme=rhyme, classify_input=classify).submit_text(text, InputKind.RHYME)

    assert calls == [("rhyme", text), ("classify", text)]
    assert result.status == Status.NEEDS_INPUT
    assert result.recommended_mode == InputKind.POEM
    assert result.original_text == text


def test_word_handler_can_use_injected_dictionary():
    lookups = []

    def lookup(key):
        lookups.append(key)
        return True

    def word(text, lookup_word, *, confirmed=False):
        assert not confirmed
        assert lookup_word(text.lower())
        return QueryResult(Status.OK, value=WordInput(text, text.lower()))

    result = IngestService(submit_word=word, lookup_word=lookup).submit_text("Москва", InputKind.WORD)

    assert lookups == ["москва"]
    assert isinstance(result, QueryResult)
    assert result.status == Status.OK
    assert result.value == WordInput("Москва", "москва")


def test_dictionary_outage_is_reported_and_logged():
    events = []

    def lookup(_key):
        raise WordLookupUnavailable

    def word(text, lookup_word, *, confirmed=False):
        lookup_word(text.lower())
        return QueryResult(Status.OK)

    service = IngestService(submit_word=word, lookup_word=lookup, record_event=events.append)
    result = service.submit_text("Москва", InputKind.WORD)

    assert result.status == Status.ERROR
    assert result.errors[0].code == "dictionary_unavailable"
    assert result.original_text == "Москва"
    assert events[-1].status == Status.ERROR
    assert events[-1].errors == tuple(result.errors)
