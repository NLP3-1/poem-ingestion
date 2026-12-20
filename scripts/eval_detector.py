"""Evaluate exact poem-body boundaries against a versioned annotation corpus."""

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from ingest.detector import find_poems
from ingest.models import Poem
from ingest.prosody import ProsodyUnavailable
from ingest.ports import Detector
from ingest.txt import read_txt


DEFAULT_CORPUS = Path(__file__).resolve().parents[1] / "samples" / "detector" / "annotations.json"
Boundary = tuple[str, int, int]
_SPLITS = ("dev", "holdout", "validation")


class CorpusError(ValueError):
    """The evaluation corpus is missing, malformed, or inconsistently annotated."""


def _load_cases(corpus: Path) -> list[dict[str, Any]]:
    try:
        cases = json.loads(corpus.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CorpusError(f"Не удалось прочитать разметку {corpus}: {error}") from error
    if not isinstance(cases, list) or not cases:
        raise CorpusError("Разметка должна содержать непустой JSON-массив документов.")
    seen: set[Path] = set()
    for index, case in enumerate(cases, 1):
        if not isinstance(case, dict):
            raise CorpusError(f"Запись {index}: ожидается JSON-объект.")
        filename = case.get("file")
        if not isinstance(filename, str) or not filename.strip() or "\0" in filename:
            raise CorpusError(f"Запись {index}: file должен содержать путь к TXT.")
        if case.get("split") not in _SPLITS:
            raise CorpusError(f"Запись {index} ({filename}): неизвестная выборка split.")
        if not isinstance(case.get("poems"), list):
            raise CorpusError(f"Запись {index} ({filename}): poems должен быть массивом.")
        try:
            path = (corpus.parent / filename).resolve()
        except (OSError, ValueError) as error:
            raise CorpusError(f"Запись {index}: некорректный путь к TXT.") from error
        if path in seen:
            raise CorpusError(f"Файл {filename} повторяется в корпусе; возможна утечка между выборками.")
        seen.add(path)
    return cases


def _expected(case: dict[str, Any], document_lines: int, blank_lines: set[int]) -> list[Boundary]:
    result: list[Boundary] = []
    for index, poem in enumerate(case["poems"], 1):
        label = f"{case['file']}, стихотворение {index}"
        if not isinstance(poem, dict):
            raise CorpusError(f"{label}: ожидается JSON-объект.")
        section, start, end = poem.get("section_id"), poem.get("start_line"), poem.get("end_line")
        if (section != "main" or type(start) is not int or type(end) is not int
                or not 1 <= start <= end <= document_lines):
            raise CorpusError(f"{label}: некорректные границы тела стихотворения.")
        if start in blank_lines or end in blank_lines:
            raise CorpusError(f"{label}: начало и конец тела не могут быть пустыми строками.")
        if poem.get("title") is not None and not isinstance(poem["title"], str):
            raise CorpusError(f"{label}: title должен быть строкой или null.")
        if "stanzas" in poem:
            stanzas = poem["stanzas"]
            if not isinstance(stanzas, list) or not stanzas or any(
                not isinstance(stanza, list) or not stanza for stanza in stanzas
            ):
                raise CorpusError(f"{label}: stanzas должен содержать непустые массивы номеров строк.")
            numbers = [number for stanza in stanzas for number in stanza]
            if any(type(number) is not int or not start <= number <= end or number in blank_lines
                   for number in numbers):
                raise CorpusError(f"{label}: строфа содержит неверную или пустую строку.")
            if numbers[0] != start or numbers[-1] != end or any(
                left >= right for left, right in zip(numbers, numbers[1:])
            ):
                raise CorpusError(f"{label}: строки строф не упорядочены или не совпадают с границами тела.")
            annotated = set(numbers)
            if any(number not in blank_lines and number not in annotated for number in range(start, end + 1)):
                raise CorpusError(f"{label}: в строфах пропущены непустые строки тела.")
        result.append((section, start, end))
    ordered = sorted(result)
    if any(left[2] >= right[1] for left, right in zip(ordered, ordered[1:])):
        raise CorpusError(f"{case['file']}: границы размеченных стихотворений пересекаются или повторяются.")
    return result


def boundary(poem: Poem) -> Boundary:
    return poem.source.section_id, poem.source.start_line, poem.source.end_line


def compare(expected: list[Boundary], predicted: list[Boundary]) -> dict[str, Any]:
    """One-to-one exact matching; overlap is diagnostic, never a true positive."""
    gold, actual = Counter(expected), Counter(predicted)
    tp = sum((gold & actual).values())
    missed = list((gold - actual).elements())
    extra = list((actual - gold).elements())
    partial = [
        {"expected": reference, "predicted": guess}
        for reference in missed for guess in extra
        if reference[0] == guess[0] and max(reference[1], guess[1]) <= min(reference[2], guess[2])
    ]
    return {"tp": tp, "fp": len(extra), "fn": len(missed),
            "missed": missed, "extra": extra, "partial_overlaps": partial}


def evaluate(corpus: Path = DEFAULT_CORPUS, *, split: str = "all",
             detector: Detector = find_poems) -> dict[str, Any]:
    if split not in (*_SPLITS, "all"):
        raise CorpusError(f"Неизвестная выборка: {split!r}.")
    cases = _load_cases(corpus)
    results = []
    for case in cases:
        if split != "all" and case["split"] != split:
            continue
        path = corpus.parent / case["file"]
        read = read_txt(path)
        if read.document is None or read.errors:
            detail = read.errors[0].text if read.errors else "Документ отсутствует."
            raise CorpusError(f"Не удалось прочитать образец {path}: {detail}")
        expected = _expected(case, len(read.document.lines), {
            line.source.start_line for line in read.document.lines if line.is_blank
        })
        predicted = [boundary(poem) for poem in detector(read.document)]
        results.append({"file": case["file"], "split": case["split"], **compare(expected, predicted)})
    if not results:
        raise CorpusError(f"В корпусе нет документов для выборки {split!r}.")
    tp, fp, fn = (sum(row[key] for row in results) for key in ("tp", "fp", "fn"))
    return {
        "split": split, "documents": len(results), "tp": tp, "fp": fp, "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "cases": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--split", choices=(*_SPLITS, "all"), default="all")
    args = parser.parse_args()
    try:
        result = evaluate(args.corpus, split=args.split)
    except (CorpusError, ProsodyUnavailable) as error:
        parser.error(str(error))
    print(json.dumps({"detector": "k2", **result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
