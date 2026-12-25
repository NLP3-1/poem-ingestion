"""Локальная сборка K7 с диспетчером K1 и подставным словарём."""

import json
import sys
from dataclasses import asdict

from ingest import IngestService
from ingest.models import InputKind
from ingest.queries import submit_rhyme, submit_word


def main() -> None:
    # Это только фикстура. Реальный lookup_word передаст команда словаря.
    dictionary = {"москва", "кровь", "любовь", "кто-то"}
    service = IngestService(
        submit_rhyme=submit_rhyme,
        submit_word=submit_word,
        lookup_word=dictionary.__contains__,
    )
    examples = [
        ("кровь — любовь", InputKind.RHYME, False),
        ("Москва — тоска", InputKind.RHYME, False),
        ("Москва — тоска", InputKind.RHYME, True),
        ("Москва", InputKind.WORD, False),
        ("Неизвестово", InputKind.WORD, False),
        ("Кто-то́!", InputKind.WORD, False),
        ("кровь любовь", InputKind.WORD, False),
        ("", InputKind.WORD, False),
        ("Тихо вечер догорает,\nСвет ложится на порог.", InputKind.RHYME, False),
    ]
    results = [
        {"mode": mode, "confirmed": confirmed,
         "result": asdict(service.submit_text(text, mode, confirmed=confirmed))}
        for text, mode, confirmed in examples
    ]
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
