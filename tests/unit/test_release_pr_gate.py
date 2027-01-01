"""Выпуск берёт результат полного набора из PR, только когда проверено то же дерево (2026-12-07).

Повтор package-quality на коммите main стоил ~35 мин без нового сигнала, если в main лежит ровно то
содержимое, что уже прошло набор в PR. Любое сомнение — полный прогон, как раньше.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.unit]

KIT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("release_pr_gate_under_test", KIT / "ai_ops_kit" / "devtools" / "release_pr_gate.py")
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

GROUPS = gate.matrix_groups((KIT / ".github" / "workflows" / "package-quality.yml").read_text(encoding="utf-8"))
REQUIRED = set(json.loads((KIT / "quality/premerge-checks.json").read_text())[gate.WORKFLOW])
RUN = {"id": 1, "run_attempt": 1, "head_sha": "a" * 40, "status": "completed", "conclusion": "success"}


def _jobs(**override):
    jobs = [{"id": i, "name": n, "run_id": 1, "run_attempt": 1, "head_sha": RUN["head_sha"],
             "status": "completed", "conclusion": "success"} for i, n in enumerate(sorted(REQUIRED), 1)]
    jobs.append({"id": 99, "name": "smoke-macos", "conclusion": "failure"})   # наблюдательная — не держит
    for j in jobs:
        if j["name"] in override:
            j["conclusion"] = override[j["name"]]
    return jobs


def _decide(**kw):
    args = {"main_tree": "t1", "head_tree": "t1", "run": RUN, "jobs": _jobs(), "groups": GROUPS,
            "required_jobs": REQUIRED, "tested_tree": "t1"} | kw
    return gate.decide(**args)


def test_matrix_groups_are_read_from_the_workflow():
    assert {"fast-1", "fast-2", "selftests-a", "selftests-m", "selftests-u", "selftests-p", "contracts"} <= GROUPS


def test_same_tree_and_fully_green_pr_run_is_reused():
    reuse, reason = _decide()
    assert reuse, reason


@pytest.mark.parametrize("kw, why", [
    ({"head_tree": None}, "не связан с PR"),
    ({"head_tree": "t2"}, "дерево main отличается"),
    ({"run": None}, "нет завершённого прогона"),
    ({"run": {"id": 1, "conclusion": "failure"}}, "failure"),
])
def test_any_doubt_means_full_gate(kw, why):
    reuse, reason = _decide(**kw)
    assert not reuse and why in reason, reason


def test_skipped_quality_job_is_not_a_pass():
    """Черновой PR пропускает quality, а прогон всё равно зелёный — такое не засчитывается."""
    name = "quality (selftests-m, .github/ci-groups/selftests-m.sh)"
    reuse, reason = _decide(jobs=_jobs(**{name: "skipped"}))
    assert not reuse and "selftests-m" in reason


def test_missing_quality_group_is_not_a_pass():
    jobs = [j for j in _jobs() if "selftests-u" not in j["name"]]
    reuse, reason = _decide(jobs=jobs)
    assert not reuse and "selftests-u" in reason


def test_release_workflow_skips_full_gate_only_when_reused():
    wf = yaml.safe_load((KIT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    jobs = wf["jobs"]
    assert jobs["check"]["outputs"]["reused"] == "${{ steps.pr_gate.outputs.reuse }}"
    assert "needs.check.outputs.reused != 'true'" in jobs["full-gate"]["if"]
    cond = jobs["release"]["if"]
    assert "needs.full-gate.result == 'success'" in cond
    assert "needs.check.outputs.reused == 'true' && needs.full-gate.result == 'skipped'" in cond
    assert "needs.field-rehearsal.result == 'success'" in cond
