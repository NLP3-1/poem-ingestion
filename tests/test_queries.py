"""Приёмочные примеры K7а/K7б без внешнего словаря и детектора."""

import pytest

from ingest.models import InputKind, RhymeInput, Status, WordInput
from ingest.ports import WordLookupUnavailable
from ingest.queries import submit_rhyme, submit_word


@pytest.mark.parametrize(("text", "originals", "keys", "stresses"), [
    ("кровь — любовь", ["кровь", "любовь"], ["кровь", "любовь"], [None, None]),
    ("снег – бег", ["снег", "бег"], ["снег", "бег"], [None, None]),
    ("дом - гром", ["дом", "гром"], ["дом", "гром"], [None, None]),
    ("свет, ответ", ["свет", "ответ"], ["свет", "ответ"], [None, None]),
    ("ночь/прочь", ["ночь", "прочь"], ["ночь", "прочь"], [None, None]),
    ("покой / прибой", ["покой", "прибой"], ["покой", "прибой"], [None, None]),
    ("  лес — вес  ", ["лес", "вес"], ["лес", "вес"], [None, None]),
    ("луч\t—\tключ", ["луч", "ключ"], ["луч", "ключ"], [None, None]),
    ("даль\u00a0—\u00a0жаль", ["даль", "жаль"], ["даль", "жаль"], [None, None]),
    ("кто-то — что-то", ["кто-то", "что-то"], ["кто-то", "что-то"], [None, None]),
    ("когда-то, куда-то", ["когда-то", "куда-то"], ["когда-то", "куда-то"], [None, None]),
    ("по-русски/по-французски", ["по-русски", "по-французски"], ["по-русски", "по-французски"], [None, None]),
    ("кто‐то — что‐то", ["кто‐то", "что‐то"], ["кто‐то", "что‐то"], [None, None]),
    ("кто‑то / что‑то", ["кто‑то", "что‑то"], ["кто‑то", "что‑то"], [None, None]),
    ("кро́вь — любо́вь", ["кро́вь", "любо́вь"], ["кровь", "любовь"], [2, 3]),
    ("за́мок, за́мок", ["за́мок", "за́мок"], ["замок", "замок"], [1, 1]),
    ("замо́к/пото́к", ["замо́к", "пото́к"], ["замок", "поток"], [3, 3]),
    ("кто-то́ — пальто́", ["кто-то́", "пальто́"], ["кто-то", "пальто"], [5, 5]),
    ("ёлка — иголка", ["ёлка", "иголка"], ["ёлка", "иголка"], [None, None]),
    ("ёлка, ме́тёлка", ["ёлка", "ме́тёлка"], ["ёлка", "метёлка"], [None, 1]),
    ("«кровь» — «любовь»", ["кровь", "любовь"], ["кровь", "любовь"], [None, None]),
    ("(дом), [гром]", ["дом", "гром"], ["дом", "гром"], [None, None]),
    ("ночь! / прочь?", ["ночь", "прочь"], ["ночь", "прочь"], [None, None]),
    ("лес, вес, навес", ["лес", "вес", "навес"], ["лес", "вес", "навес"], [None, None, None]),
    ("дом / гром — погром", ["дом", "гром", "погром"], ["дом", "гром", "погром"], [None, None, None]),
    ("мир, мир", ["мир", "мир"], ["мир", "мир"], [None, None]),
    ("Москва — тоска", ["Москва", "тоска"], ["москва", "тоска"], [None, None]),
    ("Кровь / Любовь", ["Кровь", "Любовь"], ["кровь", "любовь"], [None, None]),
    ("СНЕГ, БЕГ", ["СНЕГ", "БЕГ"], ["снег", "бег"], [None, None]),
    ("Кто-то — Что-то", ["Кто-то", "Что-то"], ["кто-то", "что-то"], [None, None]),
    ("Москва́ / тоска́", ["Москва́", "тоска́"], ["москва", "тоска"], [5, 4]),
    ("Ёлка — иголка", ["Ёлка", "иголка"], ["ёлка", "иголка"], [None, None]),
])
def test_rhyme_preserves_each_word(text, originals, keys, stresses):
    result = submit_rhyme(text, confirmed=True)
    assert result.status == Status.OK
    assert result.value == RhymeInput([
        WordInput(original, key, stress)
        for original, key, stress in zip(originals, keys, stresses, strict=True)
    ])
    assert result.original_text == text


@pytest.mark.parametrize(("text", "known", "expected"), [
    ("кровь", True, WordInput("кровь", "кровь")),
    ("любовь", False, WordInput("любовь", "любовь")),
    ("Москва", True, WordInput("Москва", "москва")),
    ("МОСКВА", True, WordInput("МОСКВА", "москва")),
    ("мОсКвА", True, WordInput("мОсКвА", "москва")),
    ("Ёлка", True, WordInput("Ёлка", "ёлка")),
    ("ёлка", False, WordInput("ёлка", "ёлка")),
    ("Е\u0308лка", True, WordInput("Е\u0308лка", "ёлка")),
    ("е\u0308\u0301лка", True, WordInput("е\u0308\u0301лка", "ёлка", 0)),
    ("маи\u0306", True, WordInput("маи\u0306", "май")),
    ("маи\u0306ски\u0301й", True, WordInput("маи\u0306ски\u0301й", "майский", 6)),
    ("ё́лка", True, WordInput("ё́лка", "ёлка", 0)),
    ("кто-то", True, WordInput("кто-то", "кто-то")),
    ("Кто-то!", True, WordInput("Кто-то", "кто-то")),
    ("что-то", False, WordInput("что-то", "что-то")),
    ("по-русски", True, WordInput("по-русски", "по-русски")),
    ("рок-н-ролл", False, WordInput("рок-н-ролл", "рок-н-ролл")),
    ("кто‐то", False, WordInput("кто‐то", "кто‐то")),
    ("кто‑то", False, WordInput("кто‑то", "кто‑то")),
    ("кто-то́", True, WordInput("кто-то́", "кто-то", 5)),
    ("за́мок", True, WordInput("за́мок", "замок", 1)),
    ("замо́к", False, WordInput("замо́к", "замок", 3)),
    ("Москва́", True, WordInput("Москва́", "москва", 5)),
    ("а́", False, WordInput("а́", "а", 0)),
    ("  ветер  ", True, WordInput("ветер", "ветер")),
    ("\tснег\t", False, WordInput("снег", "снег")),
    ("\u00a0дом\u00a0", True, WordInput("дом", "дом")),
    ("«слово»", True, WordInput("слово", "слово")),
    ("(слово)", False, WordInput("слово", "слово")),
    ("[слово]", True, WordInput("слово", "слово")),
    ("“слово”", True, WordInput("слово", "слово")),
    ("слово...", False, WordInput("слово", "слово")),
    ("слово?!", True, WordInput("слово", "слово")),
    ("СЛО́ВО", True, WordInput("СЛО́ВО", "слово", 2)),
    ("\r\nветер\r\n", False, WordInput("ветер", "ветер")),
    ("«Кто-то́!»", True, WordInput("Кто-то́", "кто-то", 5)),
    ("« Кто-то! »", True, WordInput("Кто-то", "кто-то")),
    ("( « Кто-то́! » )", True, WordInput("Кто-то́", "кто-то", 5)),
])
def test_word_lookup_receives_only_key(text, known, expected):
    calls = []

    def lookup(key):
        calls.append(key)
        return known

    result = submit_word(text, lookup)
    assert result.status == Status.OK
    assert result.value == expected
    assert result.original_text == text
    assert calls == [expected.key]


def test_rhyme_with_spaced_quotes_preserves_spelling_and_stress():
    text = "« Кто-то́! » — что-то"
    pending = submit_rhyme(text)
    expected = WordInput("Кто-то́", "кто-то", 5)
    assert pending.prompt.code == "confirm_spelling"
    assert pending.candidates == [expected]
    assert pending.original_text == text
    accepted = submit_rhyme(pending.original_text, confirmed=True)
    assert accepted.value == RhymeInput([expected, WordInput("что-то", "что-то")])


@pytest.mark.parametrize("text", ["Москва", "МОСКВА", "Москва́", "Кто-то!", "кто-То", "Ёлка"])
def test_unknown_capitalized_word_requires_confirmation_after_lookup(text):
    calls = []

    def lookup(key):
        calls.append(key)
        return False

    pending = submit_word(text, lookup)
    assert pending.status == Status.NEEDS_INPUT
    assert pending.value is None
    assert pending.prompt.code == "confirm_spelling"
    assert len(pending.candidates) == 1
    assert calls == [pending.candidates[0].key]
    assert pending.recommended_mode is None
    accepted = submit_word(text, lookup, confirmed=True)
    assert accepted.status == Status.OK
    assert accepted.value == pending.candidates[0]
    assert len(calls) == 2


@pytest.mark.parametrize("text", ["Москва — тоска", "Кровь, Любовь", "СНЕГ/БЕГ", "кто-То — пальто́"])
def test_rhyme_confirmation_preserves_spelling(text):
    pending = submit_rhyme(text)
    assert pending.status == Status.NEEDS_INPUT
    assert pending.value is None
    assert pending.prompt.code == "confirm_spelling"
    assert pending.candidates
    assert all(word.original in pending.prompt.text for word in pending.candidates)
    assert pending.original_text == text
    assert pending.recommended_mode is None
    assert submit_rhyme(text, confirmed=True).status == Status.OK


def _must_not_lookup(_key):
    pytest.fail("Некорректный ввод не должен передаваться словарю")


@pytest.mark.parametrize("text", ["", " ", "\t\r\n"])
def test_empty_input(text):
    for result, code in [(submit_word(text, _must_not_lookup), "empty_word"),
                         (submit_rhyme(text), "empty_rhyme")]:
        assert result.status == Status.NEEDS_INPUT
        assert result.prompt.code == code
        assert result.value is None
        assert result.original_text == text


@pytest.mark.parametrize("text", ["love", "кроvь", "123", "лес2", "два_слова", "кровь—любовь", "-слово", "слово-", "кто--то", "!!!"])
def test_invalid_word_is_not_looked_up_even_when_confirmed(text):
    result = submit_word(text, _must_not_lookup, confirmed=True)
    assert result.status == Status.NEEDS_INPUT
    assert result.prompt.code == "invalid_word"
    assert result.value is None


@pytest.mark.parametrize("text", ["love — blood", "кровь,,любовь", "кровь/", "/любовь", "кровь — ", "кровь—любовь", "два слова — любовь"])
def test_invalid_rhyme_has_no_partial_result(text):
    result = submit_rhyme(text, confirmed=True)
    assert result.status == Status.NEEDS_INPUT
    assert result.prompt.code == "invalid_word"
    assert result.value is None


@pytest.mark.parametrize("text", ["ќровь", "́кровь", "кро́́вь", "молоко́́", "мо́локо́"])
def test_invalid_stress_cannot_be_confirmed(text):
    for result in [submit_word(text, _must_not_lookup, confirmed=True),
                   submit_rhyme(f"{text} — любовь", confirmed=True)]:
        assert result.status == Status.NEEDS_INPUT
        assert result.prompt.code == "invalid_stress"
        assert result.value is None


@pytest.mark.parametrize("text", ["кровь любовь", "кровь — любовь", "кровь,любовь", "кровь/любовь", "кто-то что-то"])
def test_multiple_words_suggest_rhyme_without_lookup(text):
    result = submit_word(text, _must_not_lookup)
    assert result.status == Status.NEEDS_INPUT
    assert result.recommended_mode == InputKind.RHYME
    assert result.original_text == text
    assert result.value is None


def test_one_word_in_rhyme_suggests_word():
    result = submit_rhyme("кро́вь")
    assert result.status == Status.NEEDS_INPUT
    assert result.recommended_mode == InputKind.WORD
    assert result.value is None


@pytest.mark.parametrize("error_type", [WordLookupUnavailable, ConnectionError, TimeoutError])
@pytest.mark.parametrize("confirmed", [False, True])
def test_dictionary_outage_blocks_search(error_type, confirmed):
    def lookup(_key):
        raise error_type("internal dependency details")

    result = submit_word("Москва", lookup, confirmed=confirmed)
    assert result.status == Status.ERROR
    assert result.errors[0].code == "dictionary_unavailable"
    assert "internal" not in result.errors[0].text
    assert result.value is None


@pytest.mark.parametrize("answer", [None, 1, [], "yes"])
def test_ambiguous_dictionary_response_blocks_search(answer):
    result = submit_word("Москва", lambda _: answer, confirmed=True)
    assert result.status == Status.ERROR
    assert result.errors[0].code == "dictionary_invalid_response"
    assert result.value is None


@pytest.mark.parametrize("text", ["Тихо вечер догорает,\nСвет ложится на порог.", "кровь\r\nлюбовь"])
def test_multiline_input_preserved_for_k6(text):
    for result in [submit_rhyme(text), submit_word(text, _must_not_lookup)]:
        assert result.status == Status.NEEDS_INPUT
        assert result.recommended_mode == InputKind.POEM
        assert result.original_text == text
        assert result.value is None
