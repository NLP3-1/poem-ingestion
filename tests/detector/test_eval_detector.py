import json
from pathlib import Path

import pytest

from scripts.eval_detector import CorpusError, compare, evaluate, main


def test_exact_matching_counts_duplicates_and_overlaps_separately():
    expected = [("main", 1, 4), ("main", 7, 9), ("other", 1, 4)]
    predicted = [("main", 1, 4), ("main", 1, 4), ("main", 7, 8)]
    result = compare(expected, predicted)
    assert (result["tp"], result["fp"], result["fn"]) == (1, 2, 2)
    assert result["partial_overlaps"] == [{"expected": ("main", 7, 9), "predicted": ("main", 7, 8)}]


def test_eval_is_reproducible_and_has_correct_denominators():
    report = evaluate(split="dev")
    assert report == evaluate(split="dev")
    assert report["documents"] == 5
    assert report["tp"] + report["fn"] == 6
    assert report["precision"] == report["tp"] / (report["tp"] + report["fp"])
    assert report["recall"] == report["tp"] / (report["tp"] + report["fn"])


def test_linguistic_validation_has_exact_boundaries_and_no_false_positives():
    corpus = Path(__file__).resolve().parents[2] / "samples/detector/linguistic/annotations.json"
    result = evaluate(corpus, split="validation")
    assert (result["tp"], result["fp"], result["fn"]) == (3, 0, 0)


def test_missing_or_malformed_corpus_has_clear_error(tmp_path):
    path = tmp_path / "annotations.json"
    with pytest.raises(CorpusError, match="Не удалось прочитать разметку"):
        evaluate(path)
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(CorpusError, match="Не удалось прочитать разметку"):
        evaluate(path)
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(CorpusError, match="JSON-массив"):
        evaluate(path)


@pytest.mark.parametrize("poems, message", [
    ([{}], "некорректные границы"),
    ([{"section_id": "main", "start_line": True, "end_line": 3}], "некорректные границы"),
    ([{"section_id": "main", "start_line": 1, "end_line": 10}], "некорректные границы"),
    ([{"section_id": "main", "start_line": 2, "end_line": 3}], "пустыми строками"),
    ([{"section_id": "main", "start_line": 1, "end_line": 3, "stanzas": [[1, 2, 3]]}], "пустую строку"),
    ([{"section_id": "main", "start_line": 1, "end_line": 3, "stanzas": [[1, 3, 1]]}], "не упорядочены"),
    ([{"section_id": "main", "start_line": 1, "end_line": 3}] * 2, "пересекаются или повторяются"),
])
def test_invalid_annotations_cannot_create_misleading_metrics(tmp_path, poems, message):
    (tmp_path / "sample.txt").write_text("Строка\n\nЕщё строка\n", encoding="utf-8")
    path = tmp_path / "annotations.json"
    path.write_text(json.dumps([{"file": "sample.txt", "split": "dev", "poems": poems}]), encoding="utf-8")
    with pytest.raises(CorpusError, match=message):
        evaluate(path)


def test_same_document_cannot_leak_between_splits(tmp_path):
    path = tmp_path / "annotations.json"
    cases = [{"file": name, "split": split, "poems": []}
             for name, split in [("sample.txt", "dev"), ("./sample.txt", "holdout")]]
    path.write_text(json.dumps(cases), encoding="utf-8")
    with pytest.raises(CorpusError, match="утечка между выборками"):
        evaluate(path)


def test_cli_exits_with_clear_message_instead_of_traceback(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["eval_detector", "--corpus", str(tmp_path / "missing.json")])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    output = capsys.readouterr().err
    assert "Не удалось прочитать разметку" in output
    assert "Traceback" not in output


def test_missing_sample_is_reported_as_corpus_error(tmp_path):
    path = tmp_path / "annotations.json"
    path.write_text(json.dumps([{"file": "absent.txt", "split": "dev", "poems": []}]), encoding="utf-8")
    with pytest.raises(CorpusError, match="Не удалось прочитать образец"):
        evaluate(path)


def test_no_positives_reports_undefined_metrics_instead_of_dividing_by_zero(tmp_path):
    (tmp_path / "prose.txt").write_text("Обычная проза.", encoding="utf-8")
    path = tmp_path / "annotations.json"
    path.write_text(json.dumps([{"file": "prose.txt", "split": "dev", "poems": []}]), encoding="utf-8")
    report = evaluate(path)
    assert (report["tp"], report["fp"], report["fn"]) == (0, 0, 0)
    assert report["precision"] is report["recall"] is None


def test_annotation_cannot_omit_nonblank_body_lines(tmp_path):
    (tmp_path / "sample.txt").write_text("Строка 1\nСтрока 2\nСтрока 3\n", encoding="utf-8")
    path = tmp_path / "annotations.json"
    poems = [{"section_id": "main", "start_line": 1, "end_line": 3, "stanzas": [[1, 3]]}]
    path.write_text(json.dumps([{"file": "sample.txt", "split": "dev", "poems": poems}]), encoding="utf-8")
    with pytest.raises(CorpusError, match="пропущены непустые строки"):
        evaluate(path)
