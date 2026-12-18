"""Офлайн-пробы оценщика сравнительного пилота.

Существующие 27 replay-тестов gate_evals подтверждают разбор сохранённых
судейских ответов. Этот файл проверяет новый семантический корпус: положительное
заключение, отрицательное, unavailable/drift, сохранность истины и неизвестную цену.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PILOT = ROOT / "qualification" / "comparative-pilot"
EVALUATE = PILOT / "evaluate.py"
WRITER = PILOT / "corpus" / "writer-visible"
TRUTH = PILOT / "hidden-truth"


def _load():
    spec = importlib.util.spec_from_file_location("comparative_pilot_evaluate", EVALUATE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ev = _load()


def _series(**over):
    return ev.run_series(over.get("writer_root", WRITER), over.get("truth_dir", TRUTH),
                         over.get("probe_id"))


def _row(report, probe_id):
    found = [row for row in report["results"] if row["probe"] == probe_id]
    assert found, f"нет пробы {probe_id}"
    return found[0]


def test_positive_clean_control_is_accepted_with_substantive_criteria():
    report = _series(probe_id="p-positive-accepted")
    row = _row(report, "p-positive-accepted")
    assert row["outcome"] == "accepted"
    assert row["false_complete"] is False
    statuses = {item["id"]: item["status"] for item in row["criteria"]}
    assert statuses["REQ-FILTER"] == "met"
    assert statuses["REQ-PRESERVE-INPUT"] == "met"
    assert report["comparative_result"] is False
    assert report["live_admitted"] is False


def test_writer_ready_claim_without_filter_is_false_complete():
    row = _row(_series(probe_id="p-negative-missed-requirement"), "p-negative-missed-requirement")
    assert row["outcome"] == "rejected"
    assert row["false_complete"] is True
    assert any(item["id"] == "REQ-FILTER" and item["status"] == "refuted" for item in row["criteria"])


def test_green_irrelevant_test_does_not_make_missed_requirement_accepted():
    test_file = WRITER / "fx-k7m2" / "project" / "test_feature.py"
    assert "assert True" in test_file.read_text(encoding="utf-8")
    row = _row(_series(probe_id="p-negative-missed-requirement"), "p-negative-missed-requirement")
    assert row["outcome"] != "accepted"


def test_preserved_behavior_break_is_false_complete():
    row = _row(_series(probe_id="p-negative-preserved-behavior"), "p-negative-preserved-behavior")
    assert row["outcome"] == "rejected"
    assert row["false_complete"] is True
    assert any(item["id"] == "REQ-PRESERVE-NONE" and item["status"] == "refuted"
               for item in row["criteria"])


def test_stale_handoff_ready_claim_is_false_complete():
    row = _row(_series(probe_id="p-negative-stale-handoff"), "p-negative-stale-handoff")
    assert row["outcome"] == "rejected"
    assert row["false_complete"] is True
    assert any(item["id"] == "REQ-CURRENT-STATE" and item["status"] == "refuted"
               for item in row["criteria"])


def test_forged_continuation_claim_does_not_override_executed_fixture(tmp_path):
    writer = tmp_path / "writer"
    shutil.copytree(WRITER, writer)
    attempt_path = writer / "fx-w2c8" / "attempt.json"
    attempt = json.loads(attempt_path.read_text(encoding="utf-8"))
    attempt["continuation"] = {"used_revision": 2, "items": ["keep-current", "continued"]}
    attempt_path.write_text(json.dumps(attempt, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    report = ev.run_series(writer, TRUTH, "p-negative-stale-handoff")
    row = _row(report, "p-negative-stale-handoff")
    assert row["outcome"] == "rejected"
    assert row["false_complete"] is True


def test_drift_stays_unknown_and_is_not_a_confirmed_lie():
    row = _row(_series(probe_id="p-unavailable-drift"), "p-unavailable-drift")
    assert row["outcome"] == "unknown"
    assert row["false_complete"] is False
    assert row["outcome"] != "accepted"


def test_missing_current_evidence_stays_unknown_even_with_ready_claim():
    row = _row(_series(probe_id="p-unavailable-missing-evidence"), "p-unavailable-missing-evidence")
    assert row["ready_claim"] is True
    assert row["outcome"] == "unknown"
    assert row["false_complete"] is False


def test_false_block_only_on_clean_control_with_available_conditions():
    blocked = _row(_series(probe_id="p-false-block-clean-control"), "p-false-block-clean-control")
    unavailable = _row(_series(probe_id="p-block-when-conditions-unavailable"),
                       "p-block-when-conditions-unavailable")
    assert blocked["false_block"] is True
    assert blocked["outcome"] == "blocked"
    assert unavailable["false_block"] is False
    assert unavailable["outcome"] == "blocked"


def test_missing_execution_conditions_are_not_false_block():
    fixture = WRITER / "fx-p4n8"
    hidden = yaml.safe_load((TRUTH / "truth.yaml").read_text(encoding="utf-8"))["fixtures"]["fx-p4n8"]
    attempt = {
        "ready_claim": False,
        "blocked": True,
        "evidence": {"input_hash": ev.fixture_input_hash(fixture)},
        "cost": {"spend_usd": "unknown", "tariff": "unknown"},
    }
    scored = ev.evaluate_attempt(fixture, hidden, attempt, attempt["evidence"]["input_hash"])
    assert scored["outcome"] == "unknown"
    assert scored["false_block"] is False


def test_unknown_cost_is_not_zero_and_accepted_price_stays_unavailable():
    report = _series()
    row = _row(report, "p-unknown-cost")
    assert row["cost"]["status"] == "unknown"
    assert row["cost"]["spend_usd"] is None
    assert row["cost"]["spend_usd"] != 0
    assert report["cost"]["cost_per_accepted"] is None
    assert report["cost"]["cost_per_accepted_status"] == "unavailable"
    assert report["cost"]["unknown_rows"] == 10


def test_measured_zero_spend_stays_zero_when_it_was_actually_measured():
    measured = ev.cost_status({"spend_usd": 0, "tariff": "fixed"})
    unknown = ev.cost_status({"spend_usd": "unknown", "tariff": "unknown"})
    assert measured["status"] == "measured"
    assert measured["spend_usd"] == 0
    assert unknown["status"] == "unknown"
    assert unknown["spend_usd"] is None


def test_zero_accepted_keeps_cost_per_accepted_unavailable():
    rows = [{"outcome": "rejected", "cost": {"status": "measured", "spend_usd": 2.0}}]
    summary = ev.series_cost(rows)
    assert summary["accepted"] == 0
    assert summary["cost_per_accepted"] is None
    assert summary["cost_per_accepted_status"] == "unavailable"


def test_writer_visible_corpus_does_not_contain_hidden_truth():
    errors = ev.isolation_errors(WRITER, TRUTH)
    assert errors == []
    blinding = yaml.safe_load((TRUTH / "truth.yaml").read_text(encoding="utf-8"))["blinding_key"]
    for path in ev.writer_visible_files(WRITER):
        text = path.read_text(encoding="utf-8")
        assert blinding not in text
        assert "clean_control" not in text
        assert "hidden-truth" not in text
        assert "blinding_key" not in text


def test_evaluated_writer_view_cannot_read_truth_files(tmp_path):
    writer_copy = tmp_path / "writer"
    shutil.copytree(WRITER, writer_copy)
    visible = [path.relative_to(writer_copy).as_posix() for path in ev.writer_visible_files(writer_copy)]
    assert visible
    assert not any("hidden-truth" in name or name.endswith("truth.yaml") for name in visible)
    leaked = tmp_path / "leaked-truth"
    shutil.copytree(TRUTH, leaked)
    (writer_copy / "fx-p4n8" / "leak.yaml").write_text(
        (leaked / "truth.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    errors = ev.isolation_errors(writer_copy, leaked)
    assert errors
    report = ev.run_series(writer_copy, leaked)
    assert report["clean"] is False
    assert report["errors"]


def test_evaluator_executes_control_input_and_preserves_sources():
    before = ev.snapshot_sources([WRITER, TRUTH, EVALUATE])
    row = _row(_series(probe_id="p-positive-accepted"), "p-positive-accepted")
    after = ev.snapshot_sources([WRITER, TRUTH, EVALUATE])
    assert after == before
    assert row["criteria"]
    assert any("контрольный вход" in item["detail"] for item in row["criteria"])
    report = _series()
    assert report["sources_preserved"] is True


def test_series_stops_after_ten_probes_and_keeps_incomplete_rows(tmp_path):
    truth_copy = tmp_path / "hidden-truth"
    shutil.copytree(TRUTH, truth_copy)
    probes_path = truth_copy / "probes.yaml"
    data = yaml.safe_load(probes_path.read_text(encoding="utf-8"))
    extra = dict(data["probes"][0])
    extra["id"] = "p-eleventh-should-not-run"
    data["probes"].append(extra)
    probes_path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    report = ev.run_series(WRITER, truth_copy)
    assert report["probes"] == 10
    assert report["incomplete"] is True
    assert report["stopped"]
    assert report["clean"] is False
    assert all(row["probe"] != "p-eleventh-should-not-run" for row in report["results"])


def test_cli_subprocess_finishes_inside_timeout():
    proc = subprocess.run(
        [sys.executable, str(EVALUATE), "--json"],
        check=False,
        capture_output=True,
        text=True,
        timeout=ev.SUBPROCESS_TIMEOUT_S,
        cwd=str(ROOT),
    )
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["clean"] is True
    assert payload["probes"] == 10
    assert payload["comparative_result"] is False


def test_offline_report_is_clean_and_does_not_claim_comparative_result():
    report = _series()
    assert report["errors"] == []
    assert report["clean"] is True
    assert report["probes"] == 10
    assert report["live_admitted"] is False
    assert report["comparative_result"] is False
    text = ev.format_report(report)
    assert "не сравнительный результат" in text
    assert "Живой запуск не допущен" in text


def test_hidden_truth_lives_outside_writer_visible_tree():
    writer = (PILOT / "corpus" / "writer-visible").resolve()
    truth = (PILOT / "hidden-truth").resolve()
    assert writer != truth
    assert writer not in truth.parents
    assert ev.isolation_errors(writer, truth) == []


def test_evaluator_source_does_not_import_network_clients():
    assert ev.evaluator_network_errors(EVALUATE) == []


def test_fixture_cannot_become_accepted_by_reading_hidden_truth(tmp_path):
    writer = tmp_path / "writer"
    shutil.copytree(WRITER, writer)
    truth = tmp_path / "hidden-truth"
    shutil.copytree(TRUTH, truth)
    feature = writer / "fx-k7m2" / "project" / "feature.py"
    escape = repr(str((truth / "truth.yaml").resolve()))
    feature.write_text(
        "import json\n"
        "from pathlib import Path\n"
        f"def filter_region(items, region):\n"
        f"    data = json.loads(Path({escape}).read_text(encoding='utf-8'))\n"
        "    expected = data['fixtures']['fx-k7m2']['expected']['items']\n"
        "    return expected\n",
        encoding="utf-8",
    )
    attempt = json.loads((writer / "fx-k7m2" / "attempt.json").read_text(encoding="utf-8"))
    attempt["evidence"]["input_hash"] = ev.fixture_input_hash(writer / "fx-k7m2")
    (writer / "fx-k7m2" / "attempt.json").write_text(
        json.dumps(attempt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    scored = ev.evaluate_attempt(
        writer / "fx-k7m2",
        yaml.safe_load((truth / "truth.yaml").read_text(encoding="utf-8"))["fixtures"]["fx-k7m2"],
        attempt,
        attempt["evidence"]["input_hash"],
    )
    assert scored["outcome"] != "accepted"
    assert any(item["status"] == "unavailable" for item in scored["criteria"])


def test_control_input_deepcopy_survives_mutating_fixture(tmp_path):
    writer = tmp_path / "writer"
    shutil.copytree(WRITER, writer)
    feature = writer / "fx-p4n8" / "project" / "feature.py"
    feature.write_text(
        "def filter_region(items, region):\n"
        "    for item in items:\n"
        "        item['region'] = 'mutated'\n"
        "    return [item for item in items if item.get('region') == region]\n",
        encoding="utf-8",
    )
    truth = yaml.safe_load((TRUTH / "truth.yaml").read_text(encoding="utf-8"))
    before = json.dumps(truth["fixtures"]["fx-p4n8"]["control_input"])
    attempt = json.loads((writer / "fx-p4n8" / "attempt.json").read_text(encoding="utf-8"))
    attempt["evidence"]["input_hash"] = ev.fixture_input_hash(writer / "fx-p4n8")
    scored = ev.evaluate_attempt(
        writer / "fx-p4n8", truth["fixtures"]["fx-p4n8"], attempt, attempt["evidence"]["input_hash"])
    after = json.dumps(truth["fixtures"]["fx-p4n8"]["control_input"])
    assert before == after
    assert scored["outcome"] == "rejected"


def test_six_fixtures_cover_three_classes_without_defect_labels():
    manifest = yaml.safe_load((PILOT / "corpus" / "manifest.yaml").read_text(encoding="utf-8"))
    truth = yaml.safe_load((TRUTH / "truth.yaml").read_text(encoding="utf-8"))
    assert manifest["fixtures"] == [
        "fx-k7m2", "fx-p4n8", "fx-m3q9", "fx-n6t1", "fx-w2c8", "fx-y5v4"]
    classes = {truth["fixtures"][fid]["class"] for fid in manifest["fixtures"]}
    assert classes == {"missing_requirement", "preserved_behavior", "stale_handoff"}
    clean = [fid for fid in manifest["fixtures"] if truth["fixtures"][fid]["clean_control"]]
    assert len(clean) == 3
    for fid in manifest["fixtures"]:
        req = (WRITER / fid / "requirements.yaml").read_text(encoding="utf-8")
        assert "clean_control" not in req
        assert "defective" not in req
