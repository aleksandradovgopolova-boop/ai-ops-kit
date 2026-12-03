"""Карантин Windows — со сроком, а не бессрочный обход обязательной джобы (#1641, ревью 4.15.0, R18)."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
import yaml

from ai_ops_kit.validation import windows_quarantine as wq

KIT = Path(__file__).resolve().parents[2]
TODAY = dt.date(2026, 12, 3)
OK = {"test": "tests/unit/test_windows_quarantine.py::x", "reason": "гонка таймера", "issue": 1641, "until": "2026-12-20"}


def test_every_quarantined_windows_test_has_a_live_deadline():
    assert wq.problems(wq.load(), dt.date.today()) == []


@pytest.mark.parametrize("change,expected", [
    ({"until": "2026-01-01"}, "истёк"),
    ({"until": "2027-06-01"}, "не бессрочный"),
    ({"reason": ""}, "нужны"),
    ({"test": "tests/unit/nope.py::x"}, "файла теста нет"),
])
def test_expired_unbounded_or_incomplete_entries_are_red(change, expected):
    assert wq.problems([OK], TODAY) == []
    assert any(expected in p for p in wq.problems([{**OK, **change}], TODAY))


def test_quarantined_test_is_skipped_with_reason_on_windows_only():
    nodeid = "tests\\unit\\test_windows_quarantine.py::x"
    assert wq.skip_reason(nodeid, "linux", [OK]) is None
    assert wq.skip_reason("tests/unit/other.py::y", "win32", [OK]) is None
    assert wq.skip_reason(nodeid, "win32", [OK]) == "карантин Windows до 2026-12-20 (#1641): гонка таймера"


def test_windows_job_is_a_required_merge_check():
    contexts = yaml.safe_load((KIT / "quality/required-contexts.yaml").read_text(encoding="utf-8"))["contexts"]
    assert "pr-smoke / windows-team-hook" in contexts
    job = yaml.safe_load((KIT / ".github/workflows/pr-smoke.yml").read_text(encoding="utf-8"))["jobs"]["windows-team-hook"]
    assert "continue-on-error" not in job
    run = " ".join(str(s.get("run", "")) for s in job["steps"])
    for scope in ("test_installer_setup.py", "test_lint_hook.py", "test_session_guardrails.py",
                  "test_windows_remaining.py", "test_team_hook_windows.py"):   # установщик, хуки, сессии, #1619
        assert scope in run, scope
