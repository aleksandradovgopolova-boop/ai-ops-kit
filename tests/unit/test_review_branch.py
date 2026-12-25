"""Гранулярные тесты review_branch (мигрировано из test_review_branch_selftest.py).

Каждое поведение — отдельный именованный тест с настоящим assert.
"""
from __future__ import annotations

import contextlib
import io
import tempfile

import pytest

from ai_ops_kit.engine.review_branch import (
    Path,
    _git,
    review,
)
from ai_ops_kit.engine import ai_ops_run


@contextlib.contextmanager
def _review_repo():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        for a in (("init", "-q"), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
                  ("add", "-A"), ("commit", "-q", "-m", "i")):
            _git(root, *a)
        cur = _git(root, "rev-parse", "--abbrev-ref", "HEAD")[1]

        it = iter([{"op": "write", "path": "src/rv.py", "content": "x=1\n"}, {"done": True}])
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            ai_ops_run.run("рефактор", {"task_type": "ENGINEERING", "size": "small", "risk": "low",
                                        "affected_areas": ["core"], "decomposition_confirmed": True},
                           root, engine="pipeline", proposer=lambda c: next(it), execute=True,
                           feature="rv", install_deps=False, author=True)
        yield root, cur


@pytest.fixture(scope="module")
def pass_review():
    def passrev(p):
        if "--- src/rv.py ---" in p:
            return '{"kind":"reviewer-result","status":"pass","checks":[{"id":"ok","status":"pass"}]}'
        return '{"op":"read","path":"src/rv.py"}'

    with _review_repo() as (root, cur):
        _, sha_before, _ = _git(root / ".ai" / "worktrees" / "rv", "rev-parse", "HEAD")
        r = review(root, "rv", reviewer_proposer=passrev, base=cur)
        _, sha_after, _ = _git(root / ".ai" / "worktrees" / "rv", "rev-parse", "HEAD")
        return (r["verdict"], any(rv["gate"] == "code_review" and rv["status"] == "pass" for rv in r["reviews"]),
                (r.get("readiness") or {}).get("ready_for_merge"), sha_before, sha_after)


@pytest.fixture(scope="module")
def fail_review():
    with _review_repo() as (root, cur):
        failrev = lambda p: '{"kind":"reviewer-result","status":"fail","checks":[{"id":"x","status":"fail"}],"blockers":["плохо"]}'
        r = review(root, "rv", reviewer_proposer=failrev, base=cur)
        ev = root / "features" / "rv" / "branch-review.yaml"
        exists = ev.is_file()
        return (r["verdict"], (r.get("readiness") or {}).get("ready_for_merge"),
                exists, ev.read_text(encoding="utf-8") if exists else "")


@pytest.mark.slow
@pytest.mark.unit
class TestReview:
    def test_no_branch_verdict(self):
        with _review_repo() as (root, cur):
            r = review(root, "never", reviewer_proposer=lambda p: '{"kind":"reviewer-result","status":"pass"}', base=cur)
        assert r["verdict"] == "no-branch"

    def test_reviewer_pass(self, pass_review):
        verdict, passed_code_review, *_ = pass_review
        assert verdict == "pass"
        assert passed_code_review

    def test_review_is_read_only(self, pass_review):
        *_, sha_before, sha_after = pass_review
        assert sha_before == sha_after

    def test_reviewer_fail(self, fail_review):
        verdict, *_ = fail_review
        assert verdict == "needs-changes"

    def test_pass_readiness(self, pass_review):
        _, _, ready, *_ = pass_review
        assert ready is True

    def test_fail_readiness(self, fail_review):
        _, ready, *_ = fail_review
        assert ready is False

    def test_verdict_artifact_written(self, fail_review):
        _, _, exists, content = fail_review
        assert exists
        import yaml as _y
        rec = _y.safe_load(content)
        assert rec.get("verdict") == "needs-changes"
        assert bool(rec.get("created_at"))

    def test_needs_reviewer(self):
        with _review_repo() as (root, cur):
            r = review(root, "rv", reviewer_proposer=None, base=cur)
        assert r["verdict"] == "needs-reviewer"
        assert (r.get("readiness") or {}).get("ready_for_merge") is False
