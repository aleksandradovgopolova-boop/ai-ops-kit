"""Квалификация Python-входа Claude на настоящем OS runner, без вызова модели."""
import json
import os
from pathlib import Path
import shutil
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


def invoke(project, event, *, configured=False, **extra):
    payload = {"cwd": str(project), "session_id": "windows-hook", "hook_event_name": event, **extra}
    command, env = COMMAND, child_environment()
    if configured:
        settings = json.loads((project / ".claude/settings.json").read_text(encoding="utf-8"))
        script = settings["hooks"][event][0]["hooks"][0]["command"]
        # Windows System32/bash.exe может указывать на WSL. Нужен Bash установленного Git.
        bash = Path(shutil.which("git")).resolve().parents[1] / "bin/bash.exe" if os.name == "nt" else "bash"
        command = [str(bash), "-c", script]
        env.pop("PYTHONPATH", None)
        env["AI_OPS_PYTHON"] = Path(sys.executable).as_posix()
    result = subprocess.run(command, cwd=project, env=env,
                            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                            capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout.decode("utf-8"))
    if event in ("SessionStart", "UserPromptSubmit"):
        assert "hookSpecificOutput" in response, response
    return response


def test_required_claude_hook_records_russian_prompt_and_recovers_context(project):
    project = project.rename(project.with_name("проект с пробелом"))
    managed = project / ".ai/managed"
    shutil.copytree(ENTRY.parents[2] / "ai_ops_kit", managed / "ai_ops_kit",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(ENTRY, managed / "templates/runtime/team_hook.py")
    initial = invoke(project, "SessionStart", configured=True)["hookSpecificOutput"]
    assert initial["hookEventName"] == "SessionStart" and "ветка" in initial["additionalContext"]
    prompt = "Проверь отчёт о выпуске 🧪"
    handoff = invoke(project, "UserPromptSubmit", configured=True, prompt=prompt, turn_id="test-turn")["hookSpecificOutput"]
    saved = sessions.load(project, "claude-code", "windows-hook")
    assert saved["prompt"] == prompt and saved["status"] == "pending"
    assert handoff["hookEventName"] == "UserPromptSubmit" and saved["request_id"] in handoff["additionalContext"]
    resumed = invoke(project, "SessionStart", configured=True)["hookSpecificOutput"]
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
