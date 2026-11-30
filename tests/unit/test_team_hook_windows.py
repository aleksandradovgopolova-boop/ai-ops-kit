"""Квалификация Python-входа Claude на настоящем OS runner, без вызова модели."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from ai_ops_kit.lifecycle import project_session as sessions
from test_project_session import project as _project_fixture


ENTRY = Path(__file__).resolve().parents[2] / "templates/runtime/team_hook.py"
COMMAND = [sys.executable, str(ENTRY), "--runtime", "claude-code"]


@pytest.fixture
def project(tmp_path, monkeypatch):
    return _project_fixture.__wrapped__(tmp_path, monkeypatch)


def child_environment():
    return dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="cp1251", PYTHONDONTWRITEBYTECODE="1")


def invoke(project, event, **extra):
    payload = {"cwd": str(project), "session_id": "windows-hook", "hook_event_name": event, **extra}
    result = subprocess.run(COMMAND, cwd=project, env=child_environment(),
                            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                            capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout.decode("utf-8"))
    if event in ("SessionStart", "UserPromptSubmit"):
        assert "hookSpecificOutput" in response, response
    return response


def test_required_claude_hook_records_russian_prompt_and_recovers_context(project):
    initial = invoke(project, "SessionStart")["hookSpecificOutput"]
    assert initial["hookEventName"] == "SessionStart" and "ветка" in initial["additionalContext"]
    prompt = "Проверь отчёт о выпуске 🧪"
    handoff = invoke(project, "UserPromptSubmit", prompt=prompt, turn_id="test-turn")["hookSpecificOutput"]
    saved = sessions.load(project, "claude-code", "windows-hook")
    assert saved["prompt"] == prompt and saved["status"] == "pending"
    assert handoff["hookEventName"] == "UserPromptSubmit" and saved["request_id"] in handoff["additionalContext"]
    resumed = invoke(project, "SessionStart")["hookSpecificOutput"]
    assert saved["request_id"] in resumed["additionalContext"]


def test_hook_error_is_readable_utf8_without_creating_a_task(project):
    response = invoke(project, "MissingEvent")
    assert response["continue"] is False
    assert "неподдерживаемое событие" in response["stopReason"]
    assert sessions.load(project, "claude-code", "windows-hook", missing_ok=True) is None


@pytest.mark.slow
def test_unclosed_input_pipe_exits_within_external_hook_timeout(project):
    # wait() оставляет write-end открытым: read() должен прервать сам хук.
    with subprocess.Popen(COMMAND, cwd=project, env=child_environment(), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            assert process.wait(timeout=15) == 0
            response = json.loads(process.stdout.read().decode("utf-8"))
            assert response["continue"] is False and "бюджет" in response["stopReason"]
        finally:
            if process.poll() is None:
                process.kill()
    assert sessions.load(project, "claude-code", "windows-hook", missing_ok=True) is None
