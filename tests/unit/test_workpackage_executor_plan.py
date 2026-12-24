"""Гранулярные тесты workpackage_executor: иммутабельный SequencePlan/lifecycle и наследование sandbox.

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
    json,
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


# ─── v2.124: immutable SequencePlan + lifecycle ────────────────────────────────

@pytest.mark.unit
class TestSequencePlanImmutable:
    def test_sequence_plan_yaml_written(self, happy_sequence):
        root, _ = happy_sequence
        assert (root / "features" / "seq" / "sequence-plan.yaml").is_file()

    def test_sequence_base_sha_durable(self, happy_sequence):
        import yaml as _yy
        root, _ = happy_sequence
        plan = _yy.safe_load((root / "features" / "seq" / "sequence-plan.yaml").read_text(encoding="utf-8"))
        assert bool(plan.get("sequence_base_sha")) and bool(plan.get("base_ref"))

    def test_corrupt_plan_lifecycle_corrupted(self, three_area_sig):
        with tempfile.TemporaryDirectory() as td:
            rc = Path(td)
            cur_c = _mkrepo(td)
            pk = atomic_planner.decompose(three_area_sig, wid="seqc", child_root=rc)["work_packages"]
            (rc / "features" / "seqc").mkdir(parents=True, exist_ok=True)
            (rc / "features" / "seqc" / "sequence-plan.yaml").write_text("{ это: [не, валидный, yaml", encoding="utf-8")
            before = (rc / "features" / "seqc" / "sequence-plan.yaml").read_text(encoding="utf-8")
            seq_c = execute_sequence("x", three_area_sig, rc, pk, _prop_for, feature="seqc", base=cur_c,
                                     author=True, author_proposer=_author, review=True, reviewer_proposer=_pass_reviewer)
            after = (rc / "features" / "seqc" / "sequence-plan.yaml").read_text(encoding="utf-8")
            assert "lifecycle-corrupted" in (seq_c.get("error") or "")
            assert not seq_c.get("packages")
            assert after == before
            assert seq_c.get("corrupt_sha256")

    def test_per_package_lifecycle_snapshot(self, happy_sequence):
        root, seq = happy_sequence
        assert all((root / "features" / "seq" / "work-packages" / p["id"] / "run-plan.yaml").is_file()
                   for p in seq["packages"])

    def test_aggregate_ready_in_report(self, happy_sequence):
        _, seq = happy_sequence
        assert "aggregate_ready" in seq

    def test_aggregate_verify_on_final_sha(self, happy_sequence):
        _, seq = happy_sequence
        assert (seq.get("aggregate") or {}).get("verified") is True
        assert (seq.get("aggregate") or {}).get("final_sha") == seq["final_sha"]


# ─── sandbox inheritance ──────────────────────────────────────────────────────

@pytest.mark.unit
class TestSandboxInheritance:
    def test_sandbox_true_inherited(self):
        sig = {"task_type": "QUICK", "size": "large", "risk": "low",
               "affected_areas": ["catalog", "orders", "billing"]}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cur = _mkrepo(td)
            pkgs = atomic_planner.decompose(sig, wid="seqs", child_root=root)["work_packages"]
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                execute_sequence("рефактор в sandbox", sig, root, pkgs, _prop_for, feature="seqs",
                                 base=cur, sandbox=True, baseline_diff=False)
            rep0 = json.loads((root / "features" / "seqs" / "work-packages" / pkgs[0]["id"] / "report.json").read_text(encoding="utf-8"))
            assert (rep0.get("containment") or {}).get("sandbox") is True
            assert (rep0.get("containment") or {}).get("shell_mode") == "allowlist"
