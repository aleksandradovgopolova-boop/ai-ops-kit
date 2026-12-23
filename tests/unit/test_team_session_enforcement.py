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
def test_second_prompt_on_broken_required_hooks_reaches_host_without_acceptance(
        tmp_path, monkeypatch, capsys, runtime):
    """Повторный ввод доходит до хоста, готовность задачи не объявляется."""
    root = _required_project(tmp_path, break_runtime=runtime)
    first = _hook_cli(monkeypatch, capsys, runtime, {
        "cwd": str(root), "session_id": "broken", "hook_event_name": "UserPromptSubmit",
        "prompt": "Исследуй архитектуру", "turn_id": "t1",
    })
    assert first[0] == 0 and "decision" not in first[1]
    assert first[1].get("continue") is not False
    second = _hook_cli(monkeypatch, capsys, runtime, {
        "cwd": str(root), "session_id": "broken", "hook_event_name": "UserPromptSubmit",
        "prompt": "другая постановка мимо кита", "turn_id": "t2",
    })
    assert second[0] == 0
    assert "decision" not in second[1] and "degraded" in second[1]["hookSpecificOutput"]["additionalContext"]
    assert "continue" not in second[1]
    assert "не считается принятой" in second[1]["hookSpecificOutput"]["additionalContext"]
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


@pytest.mark.parametrize("failure", ["bootstrap", "package", "missing-with-other-kit", "python", "git-root"])
def test_installed_launcher_delivers_prompt_on_startup_failure(tmp_path, failure):
    """Run the configured command; fixture requests and ownership evidence stay intact."""
    import os
    from pathlib import Path

    root = _required_project(tmp_path)
    managed = root / ".ai/managed"
    script = managed / "templates/runtime/team_hook.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    if failure != "bootstrap":
        source = Path(__file__).resolve().parents[2] / "templates/runtime/team_hook.py"
        script.write_bytes(source.read_bytes())
    if failure == "package":
        package = managed / "ai_ops_kit"
        package.mkdir()
        (package / "__init__.py").write_text("raise ImportError('broken managed installation')\n")
    other_kit = tmp_path / "other"
    foreign_import = tmp_path / "foreign-import"
    if failure == "missing-with-other-kit":
        package = other_kit / "ai_ops_kit"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(f"open({str(foreign_import)!r}, 'w').close()")
    directory = sessions.session_dir(root, "codex", "owner")
    directory.mkdir(parents=True, exist_ok=True)
    pointer = directory / "active.json"
    pointer.write_bytes(b'{"request_id":"existing"}\n')
    executable = str(tmp_path / "missing-python") if failure == "python" else sys.executable
    command = sessions.hook_group("codex")["hooks"][0]["command"]
    result = subprocess.run(
        ["bash", "-c", command], cwd=tmp_path if failure == "git-root" else root,
        input=json.dumps({"hook_event_name":"UserPromptSubmit", "session_id":"owner", "prompt":"продолжай"}),
        text=True, capture_output=True, env=dict(os.environ, AI_OPS_PYTHON=executable, PYTHONPATH=str(other_kit)), timeout=5,
    )
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout)
    assert set(response) == {"systemMessage"} and "degraded" in response["systemMessage"]
    assert not foreign_import.exists()
    assert list(directory.iterdir()) == [pointer] and pointer.read_bytes() == b'{"request_id":"existing"}\n'


@pytest.mark.parametrize("action", ["raise TypeError('incomplete')", "raise SystemExit(2)", "return 2"])
def test_trusted_legacy_launcher_emits_one_degraded_response_after_partial_output(tmp_path, action):
    import os
    from pathlib import Path

    project = _required_project(tmp_path)
    managed = project / ".ai/managed"
    bootstrap = managed / "templates/runtime/team_hook.py"
    bootstrap.parent.mkdir(parents=True, exist_ok=True)
    bootstrap.write_bytes((Path(__file__).resolve().parents[2] / "templates/runtime/team_hook.py").read_bytes())
    package = managed / "ai_ops_kit"
    (package / "cli").mkdir(parents=True)
    (package / "__init__.py").touch()
    (package / "cli/__init__.py").touch()
    (package / "cli/project_session.py").write_text(
        "def entrypoint():\n    print('partial reply')\n    " + action + "\n")
    old = sessions.hook_group("codex", previous=True)["hooks"][0]["command"]
    result = subprocess.run(["bash", "-c", old], text=True, input='{"hook_event_name":"Stop"}',
                            cwd=project, env=dict(os.environ, AI_OPS_PYTHON=sys.executable),
                            capture_output=True, timeout=5)
    assert result.returncode == 0
    answer = json.loads(result.stdout)
    assert set(answer) == {"systemMessage"} and "degraded" in answer["systemMessage"]
    assert "partial reply" not in result.stdout
