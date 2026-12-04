"""Слой работает у пользователя: установка -> doctor -> хуки так, как их вызывает клиент (#1642).

ПОВОД (ревью 4.15.0, R17). Ни одна проверка не подтверждала результат пользователя: полевые сбои
хуков (#1615, #1619) и ложный успех setup существовали при зелёном CI. Здесь путь проходится целиком
на чистом репозитории с кириллицей и пробелами в пути:

  setup -> doctor без ✗ -> команды из `.claude/settings.json` и `.codex/hooks.json` исполняются
  ДОСЛОВНО через `sh -c`, как это делает клиент: старт сессии, отправка сообщения, правка файла,
  завершение хода.

Любой исход, кроме «слой работает», — красный тест: правила и контекст доставлены, задача
сохранена, гейт завершения срабатывает на невыполненной задаче и НЕ останавливает ход там, где
подтверждать нечего (первая же сборка теста поймала: Stop без задачи падал сырой ошибкой active.json).
Вывод — в кодировке cp1251 на всех ОС; на Windows тест идёт и в обязательной джобе `windows-team-hook`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.integration, pytest.mark.slow]

KIT = Path(__file__).resolve().parents[2]
INSTALLER = KIT / "installer" / "ai_ops.py"
# Кодировка русской Windows — на всех ОС: так Linux-CI ловит то же, что Windows-джоба (#1642).
ENCODING_ENV = {"PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1251"}


def _env(root, home):
    return {**os.environ, **ENCODING_ENV, "HOME": str(home), "CODEX_HOME": str(home / "codex"),
            "PYTHONDONTWRITEBYTECODE": "1", "AI_OPS_PYTHON": sys.executable,
            "CLAUDE_PROJECT_DIR": str(root), "GIT_CONFIG_NOSYSTEM": "1"}


def _run(args, root, env, stdin=None, timeout=600):
    return subprocess.run(args, cwd=root, env=env, input=stdin, capture_output=True, timeout=timeout)


def _text(proc):
    return (proc.stdout + proc.stderr).decode("utf-8", "replace")


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    if shutil.which("git") is None or shutil.which("sh") is None:
        pytest.skip("нужны git и sh — ими клиент вызывает хуки")
    base = tmp_path_factory.mktemp("e2e")
    root, home = base / "мой проект с пробелами", base / "home"
    root.mkdir()
    home.mkdir()
    env = _env(root, home)
    for args in (["git", "init", "-q"], ["git", "config", "user.email", "t@t.t"], ["git", "config", "user.name", "t"]):
        subprocess.run(args, cwd=root, check=True, capture_output=True)
    (root / "README.md").write_text("Проект\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True, capture_output=True)

    setup = _run([sys.executable, str(INSTALLER), "setup", "."], root, env)
    if setup.returncode != 0 or "Итог установки: завершена" not in _text(setup):
        journal = "\n".join(p.read_text(encoding="utf-8", errors="replace")[-4000:]
                            for p in (root / ".ai/runtime/setup").glob("*/events.jsonl"))
        pytest.fail("setup не завершён:\n" + _text(setup)[-1500:] + "\nжурнал:\n" + journal)

    cfg = root / ".ai-ops.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["project"]["name"] = "Сквозная проверка"          # то, что владелец заполняет первым
    data.setdefault("standard", {})["team_session"] = "required"
    cfg.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    update = _run([sys.executable, str(INSTALLER), "update", "--in-place"], root, env)
    assert update.returncode == 0, _text(update)[-2000:]
    return root, env


def _hooks(root, settings, event):
    data = json.loads((root / settings).read_text(encoding="utf-8"))
    commands = [h["command"] for g in data["hooks"].get(event, []) for h in g["hooks"]]
    assert commands, f"{settings}: нет хука {event}"
    return commands


def _call(root, env, settings, event, payload):
    """Вызвать хуки события дословной командой из настроек — как клиент. -> [ответ JSON]."""
    out = []
    for command in _hooks(root, settings, event):
        if settings.startswith(".codex"):
            command = command.replace("$(git rev-parse --show-toplevel 2>/dev/null)", str(root).replace("\\", "/"))
        proc = _run(["sh", "-c", command], root, env, json.dumps({**payload, "hook_event_name": event,
                                                                  "cwd": str(root)}).encode("utf-8"), 120)
        assert proc.returncode == 0, f"{event}: код {proc.returncode}\n{_text(proc)[-1500:]}"
        assert proc.stdout.strip(), f"{event}: пустой ответ\n{_text(proc)[-800:]}"
        out.append(json.loads(proc.stdout.decode("utf-8")))
    return out


def test_doctor_is_green_after_setup(project):
    root, env = project
    doctor = _run(["sh", "./ai-ops", "doctor"], root, env)
    text = _text(doctor)
    assert doctor.returncode == 0, text[-2000:]
    assert "✗" not in text, "doctor нашёл нарушение на свежей установке:\n" + text[-2000:]


def test_claude_session_start_delivers_the_rules(project):
    root, env = project
    [answer] = [a for a in _call(root, env, ".claude/settings.json", "SessionStart",
                                 {"session_id": "e2e-start", "source": "startup"}) if a]
    context = answer["hookSpecificOutput"]["additionalContext"]
    assert "Сквозная проверка" in context or str(root) in context, context
    canon = "templates/runtime/team-session.md"
    assert canon in context and (root / ".ai/managed" / canon).is_file()


def test_claude_turn_saves_the_task_and_the_stop_gate_holds_unfinished_work(project):
    root, env = project
    session = {"session_id": "e2e-turn"}
    [answer] = _call(root, env, ".claude/settings.json", "UserPromptSubmit", {**session, "prompt": "Добавь кнопку входа"})
    assert "сохранил задачу" in answer["hookSpecificOutput"]["additionalContext"]

    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    for answer in _call(root, env, ".claude/settings.json", "PostToolUse",
                        {**session, "tool_name": "Write", "tool_input": {"file_path": str(root / "app.py")}}):
        assert answer.get("decision") != "block", answer

    [stop] = _call(root, env, ".claude/settings.json", "Stop", {**session, "stop_hook_active": False})
    # Гейт сработал: задача не выполнена — ход остановлен с причиной, но не зациклен блоком.
    assert stop.get("continue") is False and "не подтвердил выполнение" in stop["stopReason"], stop
    assert stop.get("decision") != "block"
    assert "Errno" not in stop["stopReason"], stop


@pytest.mark.parametrize("settings", [".claude/settings.json", ".codex/hooks.json"])
def test_stop_without_a_saved_task_does_not_halt_the_turn(project, settings):
    root, env = project
    session = {"session_id": f"e2e-idle-{settings[1:6]}"}
    _call(root, env, settings, "SessionStart", {**session, "source": "startup"})
    for stop in _call(root, env, settings, "Stop", {**session, "stop_hook_active": False}):
        assert stop.get("continue") is not False and stop.get("decision") != "block", stop


def test_codex_receives_the_same_session_context(project):
    root, env = project
    [answer] = [a for a in _call(root, env, ".codex/hooks.json", "SessionStart",
                                 {"session_id": "e2e-codex", "source": "startup"}) if a]
    assert "team-session.md" in answer["hookSpecificOutput"]["additionalContext"]


def test_stop_hook_in_process_allows_a_session_without_a_task(project, monkeypatch):
    """Тот же Stop без задачи — вызовом обработчика в процессе: решение принимает код кита, не обёртка."""
    from ai_ops_kit.cli import project_session as cli

    root, env = project
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    answer = cli.hook("claude-code", {"hook_event_name": "Stop", "session_id": "e2e-in-process", "cwd": str(root)})
    assert answer.get("continue") is not False, answer
    assert "подтверждать нечего" in answer["systemMessage"]
