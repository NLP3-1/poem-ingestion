"""K7а/K7б: приём рифмы и слова через общие контракты 3.1."""

import re
from unicodedata import combining, normalize

from .models import InputKind, Message, QueryResult, RhymeInput, Status, WordInput
from .paste import classify_input
from .ports import WordLookup, WordLookupUnavailable


_SEPARATOR = re.compile(r"\s+[—–-]\s+|[,/]")
_WORD = re.compile(r"[А-Яа-яЁё]+(?:[-‐‑][А-Яа-яЁё]+)*")
_VOWELS = frozenset("аеёиоуыэюяАЕЁИОУЫЭЮЯ")
_STRESS = "\u0301"
_PUNCTUATION = "«»“”„\"'‘’()[]{}….,!?:;"
_WORD_EDGES = re.compile(rf"^[\s{re.escape(_PUNCTUATION)}]+|[\s{re.escape(_PUNCTUATION)}]+$")


class _InvalidWord(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.message = Message(code, message)


def _parse_word(text: str) -> WordInput:
    original = _WORD_EDGES.sub("", text)
    marked = original.replace("\u0341", _STRESS)
    plain = normalize("NFC", marked.replace(_STRESS, ""))
    if not _WORD.fullmatch(plain):
        raise _InvalidWord(
            "invalid_word",
            "Введите слово на русской кириллице; дефис допустим только внутри слова.",
        )
    stress_index = None
    if _STRESS in marked:
        position = marked.index(_STRESS)
        prefix = normalize("NFC", marked[:position])
        if marked.count(_STRESS) != 1 or not prefix or prefix[-1] not in _VOWELS:
            raise _InvalidWord(
                "invalid_stress",
                "Укажите одно ударение знаком ◌́ сразу после ударной гласной.",
            )
        # The index points to the vowel in the original spelling.
        stress_index = position - 1
        while combining(marked[stress_index]):
            stress_index -= 1
    return WordInput(original, plain.casefold(), stress_index)


def _prompt(
    text: str, code: str, message: str, *,
    mode: InputKind | None = None, candidates: list[WordInput] | None = None,
) -> QueryResult:
    return QueryResult(
        Status.NEEDS_INPUT,
        prompt=Message(code, message),
        original_text=text,
        recommended_mode=mode,
        candidates=candidates or [],
    )


def _poem_hint(text: str) -> QueryResult | None:
    if classify_input(text) != InputKind.POEM:
        return None

    # An explicit rhyme separator takes precedence over line wrapping.
    parts = _SEPARATOR.split(text.strip())
    if len(parts) > 1:
        try:
            for part in parts:
                _parse_word(part)
        except _InvalidWord:
            pass
        else:
            return None

    return _prompt(
        text, "try_poem", "Введено несколько строк. Перейдите в режим стихотворения.",
        mode=InputKind.POEM,
    )


def _capitalized(word: WordInput) -> bool:
    return any(character.isupper() for character in word.original)


def _confirm(text: str, candidates: list[WordInput]) -> QueryResult:
    spelling = ", ".join(f"«{word.original}»" for word in candidates)
    return _prompt(
        text, "confirm_spelling",
        f"Подтвердите исходное написание {spelling} или исправьте ввод.",
        candidates=candidates,
    )


def submit_rhyme(text: str, *, confirmed: bool = False) -> QueryResult:
    """Разобрать рифму; confirmed подтверждает написание текущего текста."""
    if not text.strip():
        return _prompt(text, "empty_rhyme", "Введите слова рифмы через тире с пробелами, запятую или косую черту.")
    hint = _poem_hint(text)
    if hint is not None:
        return hint
    try:
        words = [_parse_word(part) for part in _SEPARATOR.split(text.strip())]
    except _InvalidWord as error:
        return _prompt(text, error.message.code, error.message.text)
    if len(words) < 2:
        return _prompt(text, "try_word", "Введено одно слово. Перейдите в режим слова.", mode=InputKind.WORD)
    candidates = [word for word in words if _capitalized(word)]
    if candidates and not confirmed:
        return _confirm(text, candidates)
    return QueryResult(Status.OK, value=RhymeInput(words), original_text=text)


def submit_word(text: str, lookup_word: WordLookup, *, confirmed: bool = False) -> QueryResult:
    """Проверить слово в словаре до запроса подтверждения написания."""
    if not text.strip():
        return _prompt(text, "empty_word", "Введите одно слово для поиска рифм.")
    hint = _poem_hint(text)
    if hint is not None:
        return hint
    # K6 не классифицирует слова без разделителя как рифму. Для режима слова
    # такой ввод тоже требует подсказки, но не запускает словарный поиск.
    cleaned = _WORD_EDGES.sub("", text)
    parts = _SEPARATOR.split(cleaned)
    if len(parts) == 1:
        parts = cleaned.split()
    if len(parts) > 1:
        try:
            for part in parts:
                _parse_word(part)
        except _InvalidWord:
            pass
        else:
            return _prompt(
                text, "try_rhyme",
                "Введено несколько слов. Перейдите в режим рифмы и разделите слова тире с пробелами, запятой или косой чертой.",
                mode=InputKind.RHYME,
            )
    try:
        word = _parse_word(text)
    except _InvalidWord as error:
        return _prompt(text, error.message.code, error.message.text)
    try:
        found = lookup_word(word.key)
    except (WordLookupUnavailable, ConnectionError, TimeoutError):
        return QueryResult(
            Status.ERROR,
            errors=[Message("dictionary_unavailable", "Словарь временно недоступен. Повторите запрос позже.")],
            original_text=text,
        )
    if not isinstance(found, bool):
        return QueryResult(
            Status.ERROR,
            errors=[Message("dictionary_invalid_response", "Не удалось однозначно проверить слово в словаре. Повторите запрос позже.")],
            original_text=text,
        )
    if not found and _capitalized(word) and not confirmed:
        return _confirm(text, [word])
    return QueryResult(Status.OK, value=word, original_text=text)
