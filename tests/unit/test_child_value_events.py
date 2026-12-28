"""События когорты child-value: T0 неизменяем, доставка без дублей, спор → «требует сверки»."""
from __future__ import annotations

from pathlib import Path

import pytest

from ai_ops_kit.devtools import child_value_events as cve


def _path(tmp_path: Path) -> Path:
    return tmp_path / "child-value-events.jsonl"


def test_record_work_start_writes_immutable_t0(tmp_path: Path):
    path = _path(tmp_path)
    first = cve.record_work_start(
        path,
        work_id="cv-demo-1",
        request_id="#1",
        project="dashboard-kit",
        kit_sha="abc123",
        at="2026-12-14T10:00:00Z",
    )
    assert first["status"] == "recorded"
    assert first["event"]["kind"] == cve.KIND_START
    second = cve.record_work_start(
        path,
        work_id="cv-demo-1",
        request_id="#1-changed",
        project="other",
        kit_sha="deadbeef",
        at="2026-12-14T12:00:00Z",
    )
    assert second["status"] == "unchanged"
    assert second["event"]["at"] == "2026-12-14T10:00:00Z"
    assert second["event"]["kit_sha"] == "abc123"
    events = cve.load_events(path)
    assert len(events) == 1
    assert events[0]["request_id"] == "#1"


def test_record_delivery_without_start_is_refused(tmp_path: Path):
    path = _path(tmp_path)
    with pytest.raises(cve.ChildValueEventsError, match="нет work_start"):
        cve.record_delivery(
            path,
            work_id="missing",
            repo="org/repo",
            pr_number=1,
            kind=cve.KIND_PR_OPENED,
            at="2026-12-14T11:00:00Z",
        )
    assert not path.exists()


def test_duplicate_delivery_is_noop_conflict_marks_dispute(tmp_path: Path):
    path = _path(tmp_path)
    cve.record_work_start(
        path,
        work_id="cv-demo-2",
        request_id="#2",
        project="ii-sreda",
        kit_sha="aaa",
        at="2026-12-14T09:00:00Z",
    )
    first = cve.record_delivery(
        path,
        work_id="cv-demo-2",
        repo="org/app",
        pr_number=42,
        kind=cve.KIND_PR_MERGED,
        at="2026-12-14T11:00:00Z",
        sha="merge1",
    )
    assert first["status"] == "recorded"
    same = cve.record_delivery(
        path,
        work_id="cv-demo-2",
        repo="org/app",
        pr_number=42,
        kind=cve.KIND_PR_MERGED,
        at="2026-12-14T11:00:00Z",
        sha="merge1",
    )
    assert same["status"] == "unchanged"
    conflict = cve.record_delivery(
        path,
        work_id="cv-demo-2",
        repo="org/app",
        pr_number=42,
        kind=cve.KIND_PR_MERGED,
        at="2026-12-14T11:27:00Z",
        sha="merge2",
    )
    assert conflict["status"] == "disputed"
    assert conflict["dispute"]["reason"] == cve.DISPUTE_MARK
    kinds = [row["kind"] for row in cve.load_events(path)]
    assert kinds.count(cve.KIND_PR_MERGED) == 1
    assert cve.KIND_DISPUTE in kinds
    projection = cve.project_works(cve.load_events(path))
    assert projection["cv-demo-2"]["metrics_ok_for_speedup"] is False
    table = cve.render_summary_rows(projection)
    assert cve.DISPUTE_MARK in table
    assert "cv-demo-2" in table


def test_attempt_is_append_only_side_effect(tmp_path: Path):
    path = _path(tmp_path)
    cve.record_work_start(
        path,
        work_id="cv-demo-3",
        request_id="#3",
        project="dashboard-kit",
        kit_sha="bbb",
        at="2026-12-14T08:00:00Z",
    )
    before = path.read_text(encoding="utf-8")
    cve.record_attempt(
        path,
        work_id="cv-demo-3",
        attempt_id="try-2",
        at="2026-12-14T09:00:00Z",
        note="resume",
    )
    after = path.read_text(encoding="utf-8")
    assert after.startswith(before)
    assert after.count("\n") == before.count("\n") + 1
    assert cve.load_events(path)[0]["at"] == "2026-12-14T08:00:00Z"


def test_cli_render_exits_zero(tmp_path: Path):
    path = _path(tmp_path)
    cve.record_work_start(
        path,
        work_id="cv-cli",
        request_id="#9",
        project="dashboard-kit",
        kit_sha="ccc",
        at="2026-12-14T07:00:00Z",
    )
    assert cve.main(["--path", str(path), "render"]) == 0


def test_render_separates_delivery_from_explicit_acceptance(tmp_path):
    journal, report = _path(tmp_path), tmp_path / "report.md"
    cve.record_work_start(journal, work_id="w", request_id="r", project="demo",
                          kit_sha="abc", at="2026-12-14T10:00:00+01:00")
    cve.record_attempt(journal, work_id="w", attempt_id="retry", at="2026-12-14T09:01:00Z")
    for kind in (cve.KIND_PR_OPENED, cve.KIND_PR_MERGED):
        cve.record_delivery(journal, work_id="w", repo="org/demo", pr_number=1,
                            kind=kind, at="2026-12-14T09:02:00Z")
    cve.record_acceptance(journal, work_id="w", decision="accepted", mode="owner_explicit",
                          at="2026-12-14T09:03:00Z")
    before = journal.read_bytes()
    assert cve.main(["--path", str(journal), "render", "--out", str(report)]) == 0
    text = report.read_text(encoding="utf-8")
    assert "org/demo#1: 2026-12-14T09:02:00Z→2026-12-14T09:02:00Z (0.0)" in text
    assert "| 180.0 | ok |" in text
    assert journal.read_bytes() == before


@pytest.mark.parametrize("mode, decision, end", [
    ("owner_delegated", "accepted", "2026-12-14T10:00:00Z"),
    ("owner_explicit", "rejected", "2026-12-14T10:00:00Z"),
    ("owner_explicit", "accepted", "2026-12-14T10:00:00"),
    ("owner_explicit", "accepted", "2026-12-14T08:00:00Z"),
])
def test_render_requires_explicit_acceptance_and_ordered_instants(mode, decision, end):
    slot = {"t0": "2026-12-14T09:00:00Z",
            "acceptance": {"mode": mode, "decision": decision, "at": end}}
    assert "| unknown | ok |" in cve.render_summary_rows({"w": slot})


def test_dispute_withholds_both_intervals():
    start, end = "2026-12-14T09:00:00Z", "2026-12-14T10:00:00Z"
    slot = {"t0": start, "disputes": [{"field": "at"}], "metrics_ok_for_speedup": False,
            "prs": {"demo#1": {"opened_at": start, "merged_at": end}},
            "acceptance": {"mode": "owner_explicit", "decision": "accepted", "at": end}}
    text = cve.render_summary_rows({"w": slot})
    assert f"→{end} (unknown)" in text
    assert f"@ {end} | unknown | unknown |" in text


@pytest.fixture
def owner_decision(tmp_path):
    """Синтетический пример с 10 минутами календарного времени."""
    path = _path(tmp_path)
    cve.record_work_start(path, work_id="demo", request_id="r", project="demo",
                          kit_sha="abc", at="2026-12-14T10:00:00Z")
    return path, ["--path", str(path), "record-owner-decision", "--work-id", "demo",
                  "--decision", "accepted", "--at", "2026-12-14T10:10:00Z",
                  "--decision-ref", "review-1", "--result-ref", "artifact-1"]


@pytest.mark.parametrize("minutes", [None, 0, 4])
def test_owner_decision_roundtrip_preserves_measured_and_unknown(owner_decision, minutes):
    path, args = owner_decision
    if minutes is not None:
        args += ["--owner-minutes", str(minutes)]
    assert cve.main(args) == 0
    rows = cve.load_events(path)
    assert len(rows) == 2 and rows[-1].get("owner_minutes") == minutes
    text = cve.render_summary_rows(cve.project_works(rows))
    expected = minutes if minutes is not None else "unknown"
    assert f"[решение review-1, результат artifact-1] | {expected} | 600.0 |" in text


def test_owner_decision_replay_and_conflict_do_not_append(owner_decision):
    path, args = owner_decision
    assert cve.main(args + ["--owner-minutes", "4"]) == 0
    before = path.read_bytes()
    assert cve.main(args + ["--owner-minutes", "4"]) == 0
    args[args.index("--at") + 1] = "2026-12-14T11:10:00+01:00"
    assert cve.main(args + ["--owner-minutes", "4"]) == 0
    assert cve.main(args + ["--owner-minutes", "5"]) == 2
    assert path.read_bytes() == before


def test_owner_minutes_require_valid_source_and_duration(owner_decision):
    path, args = owner_decision
    before = path.read_bytes()
    assert cve.main(args + ["--owner-minutes", "11"]) == 2
    assert cve.main(args[:-1] + ["not|a-ref"]) == 2
    with pytest.raises(cve.ChildValueEventsError):
        cve.record_acceptance(path, work_id="demo", mode="owner_explicit", decision="accepted",
                              at="2026-12-14T10:10:00Z", owner_minutes=4)
    assert path.read_bytes() == before


def test_incomplete_owner_evidence_is_flagged_without_claiming_minutes(owner_decision):
    path, args = owner_decision
    assert cve.main(args + ["--owner-minutes", "4"]) == 0
    rows = cve.load_events(path)
    del rows[-1]["result_ref"]
    assert "[проверьте источник и минуты] | unknown |" in cve.render_summary_rows(cve.project_works(rows))
