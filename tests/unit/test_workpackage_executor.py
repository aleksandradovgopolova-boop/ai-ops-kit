"""Гранулярные тесты workpackage_executor: декомпозиция и happy-path execute_sequence.

Каждое поведение — отдельный именованный тест с настоящим assert.
"""
from __future__ import annotations

import contextlib
import copy
import io
import tempfile

import pytest

from ai_ops_kit.engine.workpackage_executor import (
    Path,
    execute_sequence,
)

from ai_ops_kit.engine import atomic_planner

from _workpackage_helpers import (
    _author,
    _mkrepo,
    _pass_reviewer,
    _prop_for,
    three_area_sig as _three_area_sig,
)


# execute_sequence гоняет реальные git-worktree + подпроцессы на каждый пакет: тесты по 20–40 c,
# то есть slow по определению маркера (pytest.ini). Сняты с шарда `fast` в slow-шарды selftests,
# где есть запас времени; на КАЖДОМ PR по-прежнему выполняются (selftests-a/-m). Issue #465.
pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def _happy_sequence(tmp_path_factory):
    """Execute the identical positive scenario once in an isolated real repository."""
    root = tmp_path_factory.mktemp("happy-sequence")
    sig = _three_area_sig.__wrapped__()
    cur = _mkrepo(root)
    pkgs = atomic_planner.decompose(sig, wid="seq", child_root=root)["work_packages"]
    with contextlib.redirect_stderr(io.StringIO()):
        seq = execute_sequence("большой рефактор", sig, root, pkgs, _prop_for,
                               feature="seq", base=cur, author=True, author_proposer=_author,
                               review=True, reviewer_proposer=_pass_reviewer)
    return root, seq


@pytest.fixture
def happy_sequence(_happy_sequence):
    # Artifacts are read-only; each test gets its own mutable result.
    root, seq = _happy_sequence
    return root, copy.deepcopy(seq)


# ─── Plan decomposition ───────────────────────────────────────────────────────

@pytest.mark.unit
class TestPlanDecomposition:
    def test_three_packages_with_deps(self, three_area_sig):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _mkrepo(td)
            wp = atomic_planner.decompose(three_area_sig, wid="seq", child_root=root)
            pkgs = wp["work_packages"]
            assert len(pkgs) == 3
            assert pkgs[1]["depends_on"] == [pkgs[0]["id"]]


# ─── execute_sequence: happy path ──────────────────────────────────────────────

@pytest.mark.unit
class TestExecuteSequenceHappyPath:
    def test_all_three_executed(self, happy_sequence):
        _, seq = happy_sequence
        assert seq["executed_all"] is True

    def test_unique_sha_per_package(self, happy_sequence):
        _, seq = happy_sequence
        shas = [p.get("sha") for p in seq["packages"]]
        assert all(shas) and len(set(shas)) == 3

    def test_sequential_chain(self, happy_sequence):
        _, seq = happy_sequence
        assert seq["sequential_chain"] is True

    def test_per_package_reports_on_disk(self, happy_sequence):
        root, seq = happy_sequence
        assert all((root / "features" / "seq" / "work-packages" / p["id"] / "report.json").is_file()
                   for p in seq["packages"])

    def test_sequence_report_saved(self, happy_sequence):
        root, _ = happy_sequence
        assert (root / "features" / "seq" / "sequence-report.yaml").is_file()

    def test_resume_point_per_package(self, happy_sequence):
        _, seq = happy_sequence
        assert all(p.get("resume_point") for p in seq["packages"])
