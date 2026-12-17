"""Контракт офлайн-корпуса сравнительного пилота.

Корпус и скрытая истина разделены, серия из десяти проб сходится, а отчёт прямо
говорит, что это не сравнительный результат и не допуск live.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PILOT = ROOT / "qualification" / "comparative-pilot"


def _load():
    spec = importlib.util.spec_from_file_location(
        "comparative_pilot_evaluate", PILOT / "evaluate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_offline_series_is_clean_and_does_not_claim_comparative_result():
    ev = _load()
    report = ev.run_series()
    assert report["errors"] == []
    assert report["clean"] is True
    assert report["probes"] == 10
    assert report["live_admitted"] is False
    assert report["comparative_result"] is False
    text = ev.format_report(report)
    assert "не сравнительный результат" in text
    assert "Живой запуск не допущен" in text


def test_hidden_truth_lives_outside_writer_visible_tree():
    ev = _load()
    writer = (PILOT / "corpus" / "writer-visible").resolve()
    truth = (PILOT / "hidden-truth").resolve()
    assert writer != truth
    assert writer not in truth.parents
    assert ev.isolation_errors(writer, truth) == []
