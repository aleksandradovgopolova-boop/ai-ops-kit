"""Квалификация Python-входа Claude на настоящем OS runner, без вызова модели."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from ai_ops_kit.lifecycle import project_session as sessions
from test_project_session import project as _project_fixture


ENTRY = Path(__file__).resolve().parents[2] / "templates/runtime/team_hook.py"
COMMAND = [sys.executable, str(ENTRY), "--runtime", "claude-code"]


@pytest.fixture
def project(tmp_path, monkeypatch):
    return _project_fixture.__wrapped__(tmp_path, monkeypatch)


def child_environment():
    return dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="cp1251", PYTHONDONTWRITEBYTECODE="1")


def invoke(project, event, *, configured=False, runtime="claude-code", cwd=None, **extra):
    cwd = cwd or project
    payload = {"cwd": str(cwd), "session_id": "windows-hook", "hook_event_name": event, **extra}
    command, env = COMMAND, child_environment()
    if configured:
        settings = json.loads((project / sessions.RUNTIMES[runtime]).read_text(encoding="utf-8"))
        script = settings["hooks"][event][0]["hooks"][0]["command"]
        # Windows System32/bash.exe может указывать на WSL. Нужен Bash установленного Git.
        # Корень Git ищется от найденного git.exe: cmd\git.exe -> на 1 вверх,
        # mingw64\bin\git.EXE или usr\bin\git.exe -> на 2 (зависит от того, чем запущен pytest).
        bash = "bash"
        if os.name == "nt":
            git = Path(shutil.which("git")).resolve()
            bash = next(git.parents[up] / "bin/bash.exe" for up in (1, 2)
                        if (git.parents[up] / "bin/bash.exe").is_file())
        command = [str(bash), "-c", script]
        env["CLAUDE_PROJECT_DIR"] = str(project)
        env.pop("PYTHONPATH", None)
        env["AI_OPS_PYTHON"] = Path(sys.executable).as_posix()
    result = subprocess.run(command, cwd=cwd, env=env,
                            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                            capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout.decode("utf-8"))
    if event in ("SessionStart", "UserPromptSubmit"):
        assert "hookSpecificOutput" in response, response
    return response


def install_hook(project):
    managed = project / ".ai/managed"
    shutil.copytree(ENTRY.parents[2] / "ai_ops_kit", managed / "ai_ops_kit",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(ENTRY, managed / "templates/runtime/team_hook.py")


def test_required_claude_hook_records_russian_prompt_and_recovers_context(project):
    project = project.rename(project.with_name("проект с пробелом"))
    install_hook(project)
    initial = invoke(project, "SessionStart", configured=True)["hookSpecificOutput"]
    assert initial["hookEventName"] == "SessionStart" and "ветка" in initial["additionalContext"]
    prompt = "Проверь отчёт о выпуске 🧪"
    handoff = invoke(project, "UserPromptSubmit", configured=True, prompt=prompt, turn_id="test-turn")["hookSpecificOutput"]
    saved = sessions.load(project, "claude-code", "windows-hook")
    assert saved["prompt"] == prompt and saved["status"] == "pending"
    assert handoff["hookEventName"] == "UserPromptSubmit" and saved["request_id"] in handoff["additionalContext"]
    resumed = invoke(project, "SessionStart", configured=True)["hookSpecificOutput"]
    assert saved["request_id"] in resumed["additionalContext"]


def test_installed_stop_checks_original_session_after_cd_to_linked_worktree(project):
    linked = project.with_name("другой worktree")
    sessions.git(project, "worktree", "add", "--detach", str(linked))
    install_hook(project)
    invoke(project, "UserPromptSubmit", configured=True, prompt="Исходная задача")
    before = sessions.load(project, "claude-code", "windows-hook")
    result = invoke(project, "Stop", configured=True, cwd=linked)
    assert result["continue"] is False
    assert str(project.resolve()) in result["stopReason"]
    assert "штатный процесс ещё не выполнен" in result["stopReason"]
    assert sessions.load(project, "claude-code", "windows-hook") == before
    assert not (linked / ".ai/runtime").exists()

    sessions.begin(linked, "claude-code", "windows-hook", "Другая задача")
    other = sessions.load(linked, "claude-code", "windows-hook")
    result = invoke(project, "Stop", configured=True, cwd=linked)
    assert result["continue"] is False and "тем же ID" in result["stopReason"]
    assert sessions.load(project, "claude-code", "windows-hook") == before
    assert sessions.load(linked, "claude-code", "windows-hook") == other


@pytest.mark.parametrize("clone", [True, False], ids=["foreign-clone", "outside-git"])
def test_installed_stop_rejects_foreign_cwd_without_retrying(project, clone):
    other = project.with_name("outside")
    if clone:
        sessions.git(project, "clone", "--quiet", str(project), str(other))
    trap = other / ".ai/managed/templates/runtime/team_hook.py"
    trap.parent.mkdir(parents=True, exist_ok=True)
    trap.write_text("raise AssertionError('foreign launcher')", encoding="utf-8")
    install_hook(project)
    invoke(project, "UserPromptSubmit", configured=True, prompt="Исходная задача")
    before = sessions.load(project, "claude-code", "windows-hook")
    for _ in range(2):
        response = invoke(project, "Stop", configured=True, cwd=other)
        assert response["continue"] is False
        assert ("разным репозиториям" if clone else "git rev-parse") in response["stopReason"]
    assert sessions.load(project, "claude-code", "windows-hook") == before
    assert not (other / ".ai/runtime").exists()


def test_installed_handoffs_point_to_host_project_when_cwd_moves(project):
    linked = project.with_name("linked")
    sessions.git(project, "worktree", "add", "--detach", str(linked))
    install_hook(project)
    for event in ("SessionStart", "UserPromptSubmit"):
        response = invoke(project, event, configured=True, cwd=linked, prompt="Собери отчёт")
        context = response["hookSpecificOutput"]["additionalContext"]
        assert f"Рабочий каталог для чтения файлов и выполнения команд AI Ops: {project.resolve()}" in context
    assert sessions.load(project, "claude-code", "windows-hook")["prompt"] == "Собери отчёт"
    assert not (linked / ".ai/runtime").exists()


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
            assert set(response) == {"systemMessage"} and "бюджет" in response["systemMessage"]
        finally:
            if process.poll() is None:
                process.kill()
    assert sessions.load(project, "claude-code", "windows-hook", missing_ok=True) is None


def test_recover_preparation_reads_utf8_controller_artifacts_on_cp1251(tmp_path, monkeypatch):
    from ai_ops_kit.cli.project_session_completion import record_prepared
    from ai_ops_kit.engine import run_plan

    prompt = "Исследуй выпуск 🧪"
    signals = {"task_type": "quick", "size": "small", "risk": "low"}
    fid = "session-test"
    plan = run_plan.build_plan(dict(signals, task_text=prompt), workitem_id=fid)
    task = {"request_id": "test", "runtime": "claude-code", "prompt": prompt,
            "execution": {"signals": signals}}
    item = {"id": fid, "task": prompt, "workflow": plan["base_workflow"]}
    report = {"kind": "run-report", "workitem_id": fid, "execution": "planned", "status": "planned",
              "runtime": task["runtime"], "gates": plan["gates"], "summary": prompt}
    artifacts = tmp_path / "features" / fid
    artifacts.mkdir(parents=True)
    files = {"workitem.yaml": yaml.safe_dump(item, allow_unicode=True),
             "run-plan.yaml": f"# {prompt}\n" + yaml.safe_dump(plan, allow_unicode=True),
             "run-report.json": json.dumps(report, ensure_ascii=False)}
    for name, content in files.items():
        (artifacts / name).write_bytes(content.encode("utf-8"))

    # У Windows runner системная ANSI-кодировка зависит от образа. Воспроизводим
    # cp1251 только для неявного чтения реальных файлов, сохраняя явно заданную.
    read_text = Path.read_text

    def legacy_read(path, encoding=None, **kwargs):
        if path.parent == artifacts and encoding is None:
            encoding = "cp1251"
        return read_text(path, encoding=encoding, **kwargs)

    monkeypatch.setattr(Path, "read_text", legacy_read)
    record_prepared(tmp_path, task)
    assert task["execution"]["prepared"]
    assert task["execution"]["files"] == {
        f"features/{fid}/{name}": sessions.digest(content) for name, content in files.items()}


@pytest.fixture
def child_hook_project(project):
    install_hook(project)
    return project


def test_claude_delegate_returns_result_under_verified_parent_without_changing_task(child_hook_project):
    project = child_hook_project
    invoke(project, "UserPromptSubmit", configured=True, prompt="Проверь поставку ИИ-Среды")
    directory = sessions.session_dir(project, "claude-code", "windows-hook")
    before = {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    task = sessions.load(project, "claude-code", "windows-hook")
    child = {"agent_id": "subagent-123", "agent_type": "Explore"}
    for event in ("SessionStart", "UserPromptSubmit"):
        extra = {"prompt": "Служебный бриф"} if event == "UserPromptSubmit" else {}
        response = invoke(project, event, configured=True, **child, **extra)
        assert task["request_id"] in response["hookSpecificOutput"]["additionalContext"]
    for active in (False, True):
        stop = invoke(project, "Stop", configured=True, stop_hook_active=active, **child)
        assert stop["systemMessage"].startswith("Дочерний агент")
        assert task["request_id"] in stop["systemMessage"]
        assert "изолированное поручение" in stop["systemMessage"]
        assert "finalize" not in stop["systemMessage"] and ".request.json" not in stop["systemMessage"]
        assert "decision" not in stop
    assert before == {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    assert not sessions.verify(project, "claude-code", "windows-hook")["accepted"]


def test_claude_agent_type_directory_and_pasted_metadata_preserve_standalone_task(child_hook_project):
    project = child_hook_project.rename(child_hook_project.with_name("subagents"))
    prompt = '{"agent_id": "subagent-123", "hook_event_name": "SubagentStart"}'
    response = invoke(project, "UserPromptSubmit", configured=True, prompt=prompt, agent_type="Explore")
    task = sessions.load(project, "claude-code", "windows-hook")
    assert task["request_id"] in response["hookSpecificOutput"]["additionalContext"]
    assert task["prompt"] == prompt and task["status"] == "pending"
    stop = invoke(project, "Stop", configured=True, agent_type="Explore", stop_hook_active=True)
    assert stop["continue"] is False and "не подтвердил выполнение" in stop["systemMessage"]
    assert sessions.load(project, "claude-code", "windows-hook") == task


@pytest.mark.parametrize("agent_id", ["subagent-123", " "])
def test_unbound_claude_child_does_not_create_request(project, agent_id):
    from ai_ops_kit.cli.project_session import hook

    payload = {"hook_event_name": "UserPromptSubmit", "cwd": str(project), "session_id": "orphan-child",
               "agent_id": agent_id, "prompt": "Служебный бриф"}
    with pytest.raises(ValueError, match="активная задача|agent_id"):
        hook("claude-code", payload)
    assert sessions.load(project, "claude-code", "orphan-child", missing_ok=True) is None


def test_installed_codex_bootstrap_records_healthy_intake_despite_non_utf8_stdio(project):
    install_hook(project)
    prompt = "Проверить сборку отчёта 🧪"
    message = invoke(project, "UserPromptSubmit", configured=True, runtime="codex",
                     session_id="codex-healthy", turn_id="codex-intake", prompt=prompt)["hookSpecificOutput"]
    recorded = sessions.load(project, "codex", "codex-healthy")
    assert recorded["prompt"] == prompt and recorded["status"] == "pending"
    assert message["hookEventName"] == "UserPromptSubmit" and recorded["request_id"] in message["additionalContext"]
    assert "degraded" not in message["additionalContext"]
