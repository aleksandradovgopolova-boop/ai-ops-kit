"""Synthetic only. Изолированный приёмник и SQL-представление тестовой панели."""
import json
import sqlite3
from contextlib import closing

import pytest
import yaml

from ai_ops_kit.intelligence import event_arrival, outcome_insight
from ai_ops_kit.planning import candidate_intake
from ai_ops_kit.validation import validate_product_objects

REV = "1" * 40
START, MID, END = (f"2026-10-0{i}T00:00:00Z" for i in range(1, 4))
FIRST = [REV, "a" * 32, START, MID]
NEXT = ["2" * 40, "b" * 32, MID, END]


def _export(root, args=FIRST, *, omit_c=False, swap=False):
    revision, run, start, end = args
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("create table receiver (probe text, cohort text)")
        db.executemany("insert into receiver values (?, ?)", [
            ("a", "variant" if swap else "control"),
            ("b", "control" if swap else "variant"), ("c", "variant")])
        db.execute("create view dashboard as select probe, cohort from receiver"
                   + (" where probe <> 'c'" if omit_c else ""))
        for name in ("receiver", "dashboard"):
            rows = list(map(dict, db.execute(f"select * from {name}")))
            doc = dict(source=name, scope="synthetic/kit.probe", revision=revision, run=run,
                       start=start, end=end, rows=rows)
            (root / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
        return db.execute("select count(*) from dashboard").fetchone()[0]


def _check(root, capsys, code, args=FIRST):
    assert event_arrival.main(["events", "--local-qa", str(root), *args]) == code
    raw = capsys.readouterr().out
    assert "private-canary" not in raw
    report = json.loads(raw)
    assert report["scope"] == "synthetic/kit.probe"
    assert [report[k] for k in ("revision", "run", "start", "end")] == args
    return {c["name"]: c["met"] for c in report["checks"]}


def test_qa_cannot_certify_live_arrival(tmp_path, capsys):
    assert _export(tmp_path) == 3
    assert _check(tmp_path, capsys, 0) == {
        "no_pii_in_events": True, "cohort_identification_works": True,
        "dashboard_receives_data": True}
    assert event_arrival.events_verified_live(tmp_path)["met"] is None
    assert not event_arrival.gate_evidence_entry(tmp_path)["provided"]


def test_swapped_assignments_arrive_intact(tmp_path, capsys):
    _export(tmp_path, swap=True)
    checks = _check(tmp_path, capsys, 1)
    assert checks["dashboard_receives_data"] is True
    assert checks["cohort_identification_works"] is False


@pytest.mark.parametrize("key", ["extra", "cohort"])
def test_closed_vocabulary_without_echo(tmp_path, capsys, key):
    _export(tmp_path)
    path = tmp_path / "receiver.json"
    doc = json.loads(path.read_bytes())
    doc["rows"][0][key] = "private-canary"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert _check(tmp_path, capsys, 1)["no_pii_in_events"] is False


@pytest.mark.parametrize("key", ["scope", "revision", "run", "start", "end"])
def test_stale_or_foreign_receiver(tmp_path, capsys, key):
    _export(tmp_path)
    path = tmp_path / "receiver.json"
    doc = json.loads(path.read_bytes())
    doc[key] = "other"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert set(_check(tmp_path, capsys, 1).values()) == {None}


def test_missing_panel(tmp_path, capsys):
    _export(tmp_path)
    (tmp_path / "dashboard.json").unlink()
    assert _check(tmp_path, capsys, 1)["dashboard_receives_data"] is None


def test_synthetic_lesson_to_explicit_intake_and_second_window(tmp_path, capsys):
    value = _export(tmp_path, omit_c=True)
    assert value == 2
    assert _check(tmp_path, capsys, 1)["dashboard_receives_data"] is False
    lesson = f"Synthetic kit.probe {FIRST[1]}: include c in view, expect 3 rows by {END}"
    contract = dict(schema_version=1, kind="OutcomeContract", decision="Check synthetic panel",
                    evaluation_period="24h", primary_metric=dict(name="rows", source="sqlite"),
                    baseline=dict(value=0, measured_at=START, source="empty test DB"),
                    target=dict(value=3, by=MID), guardrails=[], events=["kit.probe"],
                    decision_rules=dict(change="fix view", stop="missing input", **{"continue": "3 rows"}))
    readout = dict(schema_version=1, kind="OutcomeReadout", contract="synthetic/contract.yaml",
                   measured=dict(metric="rows", value=value, measured_at=MID),
                   target_met="no", hypothesis="inconclusive", guardrails_observed=[],
                   unexpected_effects=[], next_decision=lesson, back_to_discovery="—")
    evaluation = validate_product_objects.evaluate_outcome(contract, readout)
    assert evaluation["verdict"] == "failed"
    loop = outcome_insight.from_outcome(contract, readout, evaluation)
    candidate = loop["candidate_work"]
    assert candidate["source_insight"] == loop["insight"]["id"] and loop["next_action"]
    assert candidate["requires_human_decision"] and not candidate["active"]
    plan = tmp_path / "planning" / "plan.yaml"
    plan.parent.mkdir()
    plan.write_text("""schema_version: 1
kind: delivery-plan
goals:
  - id: synthetic
    title: Synthetic
    outcome: {visible: false}
work:
  - id: initial
    title: Test
    type: engineering
    goal: synthetic
    status: done
    owner_role: engineer
""", encoding="utf-8")
    before = plan.read_bytes()
    args = (tmp_path, [candidate["id"]], [candidate])
    candidate_intake.accept_candidates(*args, goal="synthetic")
    assert plan.read_bytes() == before
    assert candidate_intake.accept_candidates(*args, goal="synthetic", apply=True)["applied"]
    accepted = yaml.safe_load(plan.read_bytes())["work"][-1]
    assert accepted["rationale"] == lesson and accepted["status"] == "todo"
    # Simulated operator removes the filter in the next isolated run.
    observed = _export(tmp_path, NEXT)
    assert _check(tmp_path, capsys, 0, NEXT)["dashboard_receives_data"] is True
    follow_up = dict(contract, baseline=dict(value=value, measured_at=MID, source="sqlite"),
                     target=dict(value=3, by=END))
    after = dict(readout, measured=dict(metric="rows", value=observed, measured_at=END),
                 target_met="yes", next_decision="retain synthetic regression")
    assert validate_product_objects.evaluate_outcome(follow_up, after)["verdict"] == "met"


def test_receiver_copy_is_not_dashboard_evidence(tmp_path, capsys):
    _export(tmp_path)
    (tmp_path / "dashboard.json").write_bytes((tmp_path / "receiver.json").read_bytes())
    assert _check(tmp_path, capsys, 1)["dashboard_receives_data"] is None


def test_duplicate_probe_has_no_positive_coverage(tmp_path, capsys):
    _export(tmp_path)
    for path in tmp_path.glob("*.json"):
        doc = json.loads(path.read_bytes())
        doc["rows"][2] = doc["rows"][1]
        path.write_text(json.dumps(doc), encoding="utf-8")
    checks = _check(tmp_path, capsys, 1)
    assert checks["cohort_identification_works"] is False
    assert True not in checks.values()


def test_invalid_window_is_usage_error(tmp_path):
    assert event_arrival.main(["events", "--local-qa", str(tmp_path), REV, FIRST[1], MID, START]) == 2
