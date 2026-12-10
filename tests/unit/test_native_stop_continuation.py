"""Исполняемый Stop dispatcher на изолированном проекте; native модель не вызывается."""
import json

import pytest
import yaml

from ai_ops_kit.cli import project_session as cli
from ai_ops_kit.lifecycle import project_session as sessions
from test_project_session_completion import project as _project_fixture, start, reviewer_receipts

pytestmark = pytest.mark.unit


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = _project_fixture.__wrapped__(tmp_path, monkeypatch)
    path = root / ".ai-ops.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config["standard"]["native_stop_continuation"] = {"max_continuations": 1}
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return root


def stop(root, *, active=False, turn="turn-one"):
    return cli.hook("codex", {"hook_event_name": "Stop", "cwd": str(root),
                              "session_id": "complete", "turn_id": turn, "stop_hook_active": active})


@pytest.mark.parametrize("stage", ["before-finalize", "before-review"])
def test_one_request_can_continue_through_real_checks_without_second_user_input(project, monkeypatch, capsys, stage):
    task, args = start(project, monkeypatch, "codex", "research")
    capsys.readouterr()
    inputs = (task.get("input_receipts"), task.get("input_events"), task.get("input_latest"))
    if stage == "before-review":
        assert cli.main(["finalize", *args]) == 1
        capsys.readouterr()
    answer = stop(project)
    assert answer["decision"] == "block" and task["request_id"] in answer["reason"]
    issued = sessions.load(project, "codex", "complete")
    assert issued["status"] == "running" and issued["native_continuation"]["state"] == "spent"
    assert issued["native_continuation"]["turn_id"] == "turn-one"
    assert issued["native_continuation"]["config_sha256"] == sessions.digest((project / ".ai-ops.yaml").read_bytes())
    assert cli.main(["finalize", *args]) == 1
    capsys.readouterr()
    _, digests = reviewer_receipts(project, task, "codex")
    assert cli.main(["finalize", *args, "--review-digests", json.dumps(digests)]) == 0
    capsys.readouterr()
    accepted = sessions.load(project, "codex", "complete")
    assert accepted["status"] == "accepted" and sessions.verify(project, "codex", "complete")["accepted"]
    assert (project / ".ai/runtime/check-ran").read_text(encoding="utf-8") == "real check"
    assert inputs == (accepted.get("input_receipts"), accepted.get("input_events"), accepted.get("input_latest"))
    assert len(list(sessions.session_dir(project, "codex", "complete").glob("*.execution-claim"))) == 1
    assert stop(project, active=True) == {}


@pytest.mark.parametrize("active", [False, True])
def test_spent_grant_is_never_reissued_on_replay_or_native_continuation(project, monkeypatch, active):
    task, _ = start(project, monkeypatch, "codex", "research")
    assert stop(project)["decision"] == "block"
    spent = sessions.load(project, "codex", "complete")["native_continuation"]
    reply = stop(project, active=active)
    assert reply["continue"] is False and "decision" not in reply
    assert sessions.load(project, "codex", "complete")["native_continuation"] == spent


@pytest.mark.parametrize("case", ["disabled", "active", "other-turn", "unknown", "drift"])
def test_unapproved_or_unknown_stop_never_issues_continuation(project, monkeypatch, case):
    if case == "disabled":
        path = project / ".ai-ops.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        config["standard"].pop("native_stop_continuation")
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
    task, _ = start(project, monkeypatch, "codex", "research")
    if case == "unknown":
        task["verification"] = {"phase": "running"}
        sessions.write(sessions.session_dir(project, "codex", "complete") / (task["request_id"] + ".json"), task)
    if case == "drift":
        with (project / ".ai-ops.yaml").open("a", encoding="utf-8") as stream:
            stream.write("\n# changed after preparation\n")
    answer = stop(project, active=case == "active", turn="other" if case == "other-turn" else "turn-one")
    assert answer["continue"] is False and "decision" not in answer
    saved = sessions.load(project, "codex", "complete")
    assert "native_continuation" not in saved and saved["request_id"] == task["request_id"]


def test_failed_durable_write_never_returns_continuation(project, monkeypatch):
    start(project, monkeypatch, "codex", "research")
    def fail(*args, **kwargs):
        raise OSError("simulated storage failure before output")
    monkeypatch.setattr(sessions, "write", fail)
    answer = stop(project)
    assert answer["continue"] is False and "decision" not in answer


def test_only_external_evidence_does_not_spend_extra_turn(project, monkeypatch):
    from ai_ops_kit.cli import project_session_completion as completion
    def missing(_scope):
        raise FileNotFoundError("no external receipt")
    monkeypatch.setattr(completion.review_verdict, "load_model_receipt", missing)
    task, _ = start(project, monkeypatch, "codex", "research", ai_component=True)
    completion.finalize(project, "codex", "complete", {})
    _, digests = reviewer_receipts(project, task, "codex", skip={"ai_red_team"})
    waiting = completion.finalize(project, "codex", "complete", digests)
    action = completion.response(project, waiting)["host_actions"]
    assert not action["jobs"] and action["next_action"] == "await_external_evidence"
    assert stop(project)["continue"] is False
    assert "native_continuation" not in sessions.load(project, "codex", "complete")


def test_migration_barrier_prevents_spending_continuation(project, monkeypatch):
    task, _ = start(project, monkeypatch, "codex", "research")
    path = sessions.session_dir(project, "codex", "complete") / (task["request_id"] + ".json")
    before = path.read_bytes()
    with sessions.session_migration_store.barrier(project, exclusive=True):
        answer = stop(project)
    assert answer["continue"] is False and "decision" not in answer
    assert path.read_bytes() == before
