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
