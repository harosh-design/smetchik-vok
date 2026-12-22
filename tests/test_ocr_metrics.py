"""Метрики вычисляются по вручную проверенным строкам, с сохранением регистра и знаков."""
import json

import pytest

from ocr_metrics import measure


def test_word_metrics_and_missing_reference_word():
    result = measure([
        {"role": "name", "raw": "труда лист", "text": "труба лис", "expected": "новая труба лист"},
        {"role": "name", "raw": "кот", "text": "кот", "expected": "кот"},
        {"role": "name", "raw": "не проверено", "text": "не проверено"},
    ])
    assert result["lines"] == 2 and result["words"] == 4
    assert result["raw"]["wer"] == result["decoded"]["wer"] == .5
    assert result["changed"] == 2 and result["fixed"] == 1 and result["damaged"] == 1
    assert result["correction_precision"] == result["regression_rate"] == .5
    assert result["decoded"]["exact_mark_accuracy"] is None


def test_mark_accuracy_requires_all_lines_and_exact_text():
    mark = {"page": 2, "role": "mark", "raw": "A", "text": "А", "expected": "А"}
    result = measure([
        {**mark, "row": 1},
        {**mark, "row": 2},
        {**mark, "row": 2, "raw": "ТУ", "text": "ТУ", "expected": "ту"},
        {**mark, "row": 3},
        {"page": 2, "role": "mark", "row": 3, "raw": "X", "text": "X"},
    ])
    assert result["marks"] == 2
    assert result["raw"]["cer"] == 1 and result["decoded"]["cer"] == .4
    assert result["raw"]["exact_mark_accuracy"] == 0
    assert result["decoded"]["exact_mark_accuracy"] == .5


def test_undefined_rates_and_missing_annotations():
    assert measure([{"role": "name", "raw": "а", "text": "а", "expected": "а"}])["correction_precision"] is None
    with pytest.raises(ValueError, match="expected"):
        measure([{"role": "name", "raw": "а", "text": "а"}])


def test_trace_is_opt_in_and_separate_from_answer(tmp_path, monkeypatch):
    import solve
    import smetchik.pipeline as pipeline

    record = {"role": "name", "raw": "труда", "text": "труба", "corrections": []}
    answer = {"materials": [], "works": []}

    def run(path, trace=None):
        if trace is not None:
            trace.append(record)
        return answer

    monkeypatch.setattr(pipeline, "run", run)
    dst, trace = tmp_path / "answer.json", tmp_path / "trace.json"
    argv = ["solve.py", "sample.pdf", str(dst)]
    assert solve.main(argv) == 0 and not trace.exists()
    assert solve.main([*argv, "--trace", str(trace)]) == 0
    assert json.loads(trace.read_text(encoding="utf-8")) == [record]
    assert json.loads(dst.read_text()) == answer
    with pytest.raises(SystemExit):
        solve.main([*argv, "--trace", str(dst)])
