"""Ожидание независимого code_review и ошибки доставленного заключения (#1619)."""
import errno
import os

import pytest

from ai_ops_kit.cli import project_session_completion as completion
from ai_ops_kit.engine import reviewer_handoff
from ai_ops_kit.lifecycle import project_session as sessions


@pytest.fixture
def review(tmp_path, monkeypatch):
    task = {"request_id": "one", "session_id": "writer", "runtime": "claude-code",
            "binding": {"head": "base"}, "execution": {"signals": {}}}
    current = {"root": str(tmp_path), "head": "result", "source_sha256": "source",
               "managed_sha256": "managed", "config_sha256": "config"}
    plan = tmp_path / "features/session-one/run-plan.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text("gates: [code_review]\n", encoding="utf-8")
    monkeypatch.setattr(sessions, "git", lambda *_args: "result.py")
    return tmp_path, task, current


def test_absent_verdict_names_reviewer_request_destination_and_resume(review):
    root, task, current = review
    handoff, accepted, missing, pending = completion.review_inputs(root, task, current, {})
    path = reviewer_handoff.verdict_path(handoff, "code_review")
    request = reviewer_handoff.request_path(handoff, "code_review")
    assert accepted == {} and pending == [request]
    assert request.is_file() and not path.exists()
    assert len(missing) == 1
    assert all(part in missing[0] for part in ("ожидается независимое ревью", "code-reviewer",
               str(request.relative_to(root)), str(path.relative_to(root)), "finalize", "--review-digests"))
    assert "Errno" not in missing[0]


@pytest.mark.parametrize("damage", ["malformed", "mismatch", "permission", "missing-with-digest"])
def test_review_errors_are_not_reported_as_normal_wait(review, damage, monkeypatch):
    root, task, current = review
    handoff = sessions.session_dir(root, "claude-code", "writer") / "one.reviews"
    path = reviewer_handoff.verdict_path(handoff, "code_review")
    path.parent.mkdir(parents=True)
    if damage in {"malformed", "mismatch"}:
        path.write_bytes(b"{" if damage == "malformed" else b"{}")
    digests = {"code_review": "0" * 64}
    if damage == "permission":
        digests = {}
        original = os.open

        def open_with_denial(name, *args, **kwargs):
            if name == path:
                raise PermissionError(errno.EACCES, "access denied", os.fspath(path))
            return original(name, *args, **kwargs)

        monkeypatch.setattr(os, "open", open_with_denial)
    _, accepted, missing, pending = completion.review_inputs(root, task, current, digests)
    assert accepted == {} and pending == [reviewer_handoff.request_path(handoff, "code_review")]
    assert len(missing) == 1 and "ожидается независимое ревью" not in missing[0]
    if damage == "permission":
        assert "access denied" in missing[0]
