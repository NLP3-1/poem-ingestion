"""Подключение настоящих обработчиков K7 через существующие порты K1."""

import json
from pathlib import Path

import pytest

from ingest import IngestService
from ingest.models import ExtractionResult, InputKind, QueryResult, RhymeInput, Status, WordInput
from ingest.queries import submit_rhyme, submit_word


_MODES = json.loads(
    (Path(__file__).resolve().parents[2] / "samples/paste/modes.json").read_text(encoding="utf-8")
)


def _service(**kwargs):
    return IngestService(submit_rhyme=submit_rhyme, submit_word=submit_word, **kwargs)


@pytest.mark.parametrize("case", _MODES, ids=lambda case: case["mode"])
def test_k7_mode_hints_use_shared_k6_examples(case):
    service = _service(lookup_word=lambda _: False)
    expected = InputKind(case["mode"])
    initial = InputKind.WORD if expected == InputKind.RHYME else InputKind.RHYME
    hint = service.submit_text(case["text"], initial)
    assert hint.status == Status.NEEDS_INPUT
    assert hint.original_text == case["text"]
    if expected == InputKind.UNKNOWN:
        assert hint.recommended_mode is None
        return

    assert hint.recommended_mode == expected
    accepted = service.submit_text(hint.original_text, hint.recommended_mode)
    assert accepted.status == Status.OK
    if expected == InputKind.POEM:
        poem, = accepted.poems
        assert [line.text for line in poem.stanzas[0]] == case["text"].splitlines()


def test_real_rhyme_handler_confirmation_and_request_events():
    events = []
    service = _service(record_event=events.append)
    pending = service.submit_text("Москва́ — тоска́", InputKind.RHYME)
    assert isinstance(pending, QueryResult)
    assert pending.status == Status.NEEDS_INPUT
    assert pending.candidates == [WordInput("Москва́", "москва", 5)]
    assert pending.recommended_mode is None
    accepted = service.submit_text(pending.original_text, InputKind.RHYME, confirmed=True)
    assert accepted.status == Status.OK
    assert accepted.value == RhymeInput([
        WordInput("Москва́", "москва", 5), WordInput("тоска́", "тоска", 4),
    ])
    assert [event.phase for event in events] == ["started", "finished", "started", "finished"]
    assert events[1].prompt == pending.prompt
    assert events[3].status == Status.OK


def test_user_can_correct_capitalization_before_resubmitting():
    service = _service(lookup_word=lambda _: False)
    pending = service.submit_text("Кто-то!", InputKind.WORD)
    assert pending.status == Status.NEEDS_INPUT
    accepted = service.submit_text("кто-то!", InputKind.WORD)
    assert accepted.status == Status.OK
    assert accepted.value == WordInput("кто-то", "кто-то")
    assert service.submit_text("кто-то — что-то", InputKind.RHYME).status == Status.OK


@pytest.mark.parametrize("known", [False, True])
def test_real_word_handler_uses_dictionary_before_confirmation(known):
    lookups = []

    def lookup(key):
        lookups.append(key)
        return known

    service = _service(lookup_word=lookup)
    pending = service.submit_text("Москва", InputKind.WORD)
    assert lookups == ["москва"]
    assert pending.status == (Status.OK if known else Status.NEEDS_INPUT)
    accepted = service.submit_text("Москва", InputKind.WORD, confirmed=True)
    assert accepted.status == Status.OK
    assert accepted.value == WordInput("Москва", "москва")


@pytest.mark.parametrize("mode", [InputKind.RHYME, InputKind.WORD])
def test_couplet_is_offered_to_k6_and_real_detector_after_mode_change(mode):
    text = "Тихо вечер догорает,\r\n\tСвет ложится на порог."

    def lookup(_key):
        pytest.fail("Двустишие не передается в словарь")

    service = _service(lookup_word=lookup)
    hint = service.submit_text(text, mode)
    assert hint.status == Status.NEEDS_INPUT
    assert hint.original_text == text
    assert hint.recommended_mode == InputKind.POEM
    accepted = service.submit_text(hint.original_text, hint.recommended_mode)
    assert isinstance(accepted, ExtractionResult)
    assert accepted.status == Status.OK
    poem, = accepted.poems
    assert [line.text for line in poem.stanzas[0]] == text.splitlines()
    assert poem.stanzas[0][1].indent == "\t"


def test_two_words_can_be_resubmitted_as_rhyme():
    service = _service(lookup_word=lambda _: False)
    hint = service.submit_text("кровь любовь", InputKind.WORD)
    assert hint.status == Status.NEEDS_INPUT
    assert hint.recommended_mode == InputKind.RHYME
    assert hint.original_text == "кровь любовь"
    accepted = service.submit_text("кровь — любовь", hint.recommended_mode)
    assert accepted.status == Status.OK
    assert accepted.value == RhymeInput([WordInput("кровь", "кровь"), WordInput("любовь", "любовь")])


@pytest.mark.parametrize("text", ["кровь,\nлюбовь", "кровь /\r\nлюбовь", "кровь —\n\tлюбовь"])
def test_wrapped_rhyme_stays_in_rhyme_mode(text):
    def lookup(_key):
        pytest.fail("Слова рифмы не передаются в словарь")

    service = _service(lookup_word=lookup)
    hint = service.submit_text(text, InputKind.WORD)
    assert hint.status == Status.NEEDS_INPUT
    assert hint.recommended_mode == InputKind.RHYME
    assert hint.original_text == text

    result = service.submit_text(hint.original_text, hint.recommended_mode)
    assert result.status == Status.OK
    assert result.value == RhymeInput([WordInput("кровь", "кровь"), WordInput("любовь", "любовь")])
    assert result.original_text == text


def test_real_word_handler_logs_dictionary_outage():
    events = []

    def lookup(_key):
        raise TimeoutError

    result = _service(lookup_word=lookup, record_event=events.append).submit_text("Москва", InputKind.WORD)
    assert result.status == Status.ERROR
    assert result.errors[0].code == "dictionary_unavailable"
    assert events[-1].errors == tuple(result.errors)
    assert events[-1].status == Status.ERROR
