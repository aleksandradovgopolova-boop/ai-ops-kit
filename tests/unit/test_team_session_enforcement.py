"""Required team_session: event-shaped fail-closed без live Claude/Codex аккаунтов."""
from __future__ import annotations

import io
import json
import subprocess
import sys

import pytest
import yaml

from ai_ops_kit.cli import project_session as cli
from ai_ops_kit.lifecycle import child_doctor
from ai_ops_kit.lifecycle import project_session as sessions


def _required_project(tmp_path, *, break_runtime=None):
    root = tmp_path / "project"
    root.mkdir()
    for args in (("init", "-q"), ("config", "user.name", "fixture"),
                 ("config", "user.email", "fixture@example.test")):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    (root / ".ai-ops.yaml").write_text(yaml.safe_dump({
        "parent": {"installed_version": "4.11.4"},
        "standard": {"team_session": "required"},
    }), encoding="utf-8")
    policy = root / ".ai/managed" / sessions.POLICY
    policy.parent.mkdir(parents=True)
    policy.write_text("fixture policy", encoding="utf-8")
    (root / ".ai/managed/VERSION").write_text("4.11.4", encoding="utf-8")
    (root / "ai-ops").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (root / "ai-ops").chmod(0o755)
    for name in ("AGENTS.md", "CLAUDE.md"):
        (root / name).write_text(sessions.instruction_block(), encoding="utf-8")
    for runtime, relative in sessions.RUNTIMES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if break_runtime == runtime:
            path.write_text("{}\n", encoding="utf-8")
        else:
            path.write_text(json.dumps({
                "hooks": {event: [sessions.hook_group(runtime)] for event in sessions.EVENTS},
            }), encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "fixture"], check=True, capture_output=True)
    return root


def _hook_cli(monkeypatch, capsys, runtime, payload):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())))
    code = cli.main(["--runtime", runtime])
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("runtime", sessions.RUNTIMES)
def test_healthy_user_prompt_records_task_without_block(tmp_path, monkeypatch, capsys, runtime):
    """positive: целые hooks + required → постановка сохранена, decision:block нет."""
    root = _required_project(tmp_path)
    code, out = _hook_cli(monkeypatch, capsys, runtime, {
        "cwd": str(root), "session_id": "ok", "hook_event_name": "UserPromptSubmit",
        "prompt": "Исследуй агентную архитектуру", "turn_id": "t1",
    })
    assert code == 0
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "decision" not in out and out.get("continue") is not False
    task = sessions.load(root, runtime, "ok")
    assert task["status"] == "pending" and task["prompt"] == "Исследуй агентную архитектуру"


@pytest.mark.parametrize("runtime", sessions.RUNTIMES)
def test_second_prompt_on_broken_required_hooks_stays_decision_block(
        tmp_path, monkeypatch, capsys, runtime):
    """fail-closed: повтор UserPromptSubmit после config-block — decision:block, не Stop."""
    root = _required_project(tmp_path, break_runtime=runtime)
    first = _hook_cli(monkeypatch, capsys, runtime, {
        "cwd": str(root), "session_id": "broken", "hook_event_name": "UserPromptSubmit",
        "prompt": "Исследуй архитектуру", "turn_id": "t1",
    })
    assert first[0] == 0 and first[1].get("decision") == "block"
    assert first[1].get("continue") is not False
    second = _hook_cli(monkeypatch, capsys, runtime, {
        "cwd": str(root), "session_id": "broken", "hook_event_name": "UserPromptSubmit",
        "prompt": "другая постановка мимо кита", "turn_id": "t2",
    })
    assert second[0] == 0
    assert second[1].get("decision") == "block", second[1]
    assert "continue" not in second[1]
    assert "не считается принятой" in second[1]["reason"]
    # Stop по-прежнему fail-closed без модельного цикла.
    stop = _hook_cli(monkeypatch, capsys, runtime, {
        "cwd": str(root), "session_id": "broken", "hook_event_name": "Stop",
    })
    assert stop[1]["continue"] is False and "decision" not in stop[1]


@pytest.mark.parametrize("runtime", sessions.RUNTIMES)
def test_broken_required_session_start_and_doctor_leave_visible_side_effects(
        tmp_path, monkeypatch, capsys, runtime):
    """side-effect: SessionStart пишет причину; doctor блокирует; accepted нет."""
    root = _required_project(tmp_path, break_runtime=runtime)
    code, out = _hook_cli(monkeypatch, capsys, runtime, {
        "cwd": str(root), "session_id": "start", "hook_event_name": "SessionStart",
        "source": "startup",
    })
    assert code == 0
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "повреждено" in context and "doctor" in context
    assert out.get("continue") is not False
    report = child_doctor.assess(root)
    team = next(c for c in report["checks"] if c["check"] == "проектное подключение Claude/Codex")
    assert team["ok"] is False and team["check"] in report["blocking"]
    assert child_doctor.main(["child_doctor", str(root)]) == 1
    assert sessions.load(root, runtime, "start", missing_ok=True) is None
