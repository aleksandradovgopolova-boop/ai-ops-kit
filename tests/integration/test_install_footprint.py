"""След установки: минимальный профиль — правила и хуки, число файлов замерено (#1644, ревью 4.15.0, R14).

ПОВОД — ЗАМЕР. В репозиторий из двух файлов `setup` клал 772 файла (+120 933 строки) и 12 workflow.
Здесь оба профиля ставятся в чистый репозиторий и считаются тем, что попадает в историю проекта
(`git ls-files` + неигнорируемое). README обязан называть фактический след — тест сверяет его числа.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.integration, pytest.mark.slow]

KIT = Path(__file__).resolve().parents[2]
MINIMAL_MAX_FILES = 300          # потолок минимального профиля; рост сверх — осознанное решение
TOLERANCE = 0.15                 # README называет числа «около»; расхождение больше — README устарел


def _profile_module():
    spec = importlib.util.spec_from_file_location("install_profile_under_test", KIT / "installer" / "install_profile.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _env(home):
    return {**os.environ, "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1", "AI_OPS_PYTHON": sys.executable}


def _install(tmp_path, name, *flags):
    root, home = tmp_path / name, tmp_path / f"{name}-home"
    root.mkdir()
    home.mkdir()
    for args in (["git", "init", "-q"], ["git", "config", "user.email", "t@t.t"], ["git", "config", "user.name", "t"]):
        subprocess.run(args, cwd=root, check=True, capture_output=True)
    (root / "README.md").write_text("Проект\n", encoding="utf-8")
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True, capture_output=True)
    r = subprocess.run([sys.executable, str(KIT / "installer" / "ai_ops.py"), "setup", ".", *flags],
                       cwd=root, env=_env(home), capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert r.returncode == 0 and "Итог установки: завершена" in r.stdout, (r.stdout + r.stderr)[-2000:]
    return root, home


def _footprint(root):
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=root,
                            check=True, capture_output=True, text=True).stdout.split("\n")
    files = [f for f in listed if f]
    lines = sum((root / f).read_bytes().count(b"\n") for f in files if (root / f).is_file())
    return files, lines


@pytest.fixture(scope="module")
def minimal(tmp_path_factory):
    return _install(tmp_path_factory.mktemp("fp"), "minimal", "--minimal")


def test_minimal_profile_is_rules_and_hooks_without_workflows(minimal):
    root, home = minimal
    files, _ = _footprint(root)
    assert len(files) <= MINIMAL_MAX_FILES, f"минимальный профиль вырос: {len(files)} файлов"
    assert not [f for f in files if f.startswith(".github/")], "workflow в минимальном профиле — только по выбору"
    assert not (root / ".claude/commands").exists() or not list((root / ".claude/commands").iterdir())
    cfg = yaml.safe_load((root / ".ai-ops.yaml").read_text(encoding="utf-8"))
    assert cfg["install_profile"] == "minimal" and cfg["ci_workflows"] is False
    assert any(f.startswith(".ai/managed/rules/") for f in files)

    env = _env(home)
    doctor = subprocess.run(["sh", "./ai-ops", "doctor"], cwd=root, env=env, capture_output=True, text=True, encoding="utf-8")
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    lifecycle = root / ".ai/managed/ai_ops_kit/lifecycle"
    assert (lifecycle / "project_session_config.py").is_file()
    assert (lifecycle / "session_read_budget.py").is_file()
    assert not (lifecycle / "session_migration_store.py").exists(), "read-only диагностика не требует хранилища миграций"
    assert not (lifecycle / "project_session.py").exists(), "диагностика не требует исполнения командной сессии"
    [hook] = [h["command"] for g in json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
              ["hooks"]["PostToolUse"] for h in g["hooks"]]
    lint = subprocess.run(["sh", "-c", hook], cwd=root, capture_output=True, text=True, encoding="utf-8",
                          env={**env, "CLAUDE_PROJECT_DIR": str(root)},
                          input=json.dumps({"hook_event_name": "PostToolUse", "cwd": str(root), "tool_name": "Write",
                                            "tool_input": {"file_path": str(root / "app.py")}}))
    assert lint.returncode == 0 and "lint-hook" in lint.stdout, lint.stdout + lint.stderr

    engine = subprocess.run(["sh", "./ai-ops", "plan"], cwd=root, env=env, capture_output=True, text=True, encoding="utf-8")
    assert engine.returncode == 2 and "install_profile: full" in engine.stderr, engine.stderr
    assert "Traceback" not in engine.stderr


def test_owner_turns_workflows_on_by_choice(tmp_path):
    root, home = _install(tmp_path, "minimal", "--minimal")
    cfg_path = root / ".ai-ops.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["ci_workflows"] = True
    cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    r = subprocess.run([sys.executable, str(KIT / "installer" / "ai_ops.py"), "update", "--in-place"], cwd=root,
                       env=_env(home), capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
    assert list((root / ".github" / "workflows").glob("ai-ops-*.yml"))


def test_readme_names_the_measured_footprint(minimal, tmp_path):
    full_root, _ = _install(tmp_path, "full")
    measured = {"full": _footprint(full_root), "minimal": _footprint(minimal[0])}
    assert not any(f.startswith(".github/") for f in measured["minimal"][0]), "README описывает профиль без workflow"
    text = (KIT / "README.md").read_text(encoding="utf-8")
    stated = re.search(r"Полный профиль кладёт в репозиторий около (\d+) файлов \(около (\d+) тыс\. строк\)", text)
    stated_min = re.search(r"около (\d+) файлов \(около (\d+) тыс\. строк\), без workflow", text)
    assert stated and stated_min, "README не называет след установки"
    for (files, kilolines), (real_files, real_lines) in (
            ((int(stated[1]), int(stated[2])), measured["full"]),
            ((int(stated_min[1]), int(stated_min[2])), measured["minimal"])):
        assert abs(files - len(real_files)) <= TOLERANCE * len(real_files), (files, len(real_files))
        assert abs(kilolines * 1000 - real_lines) <= TOLERANCE * real_lines, (kilolines, real_lines)
    workflows = [f for f in measured["full"][0] if f.startswith(".github/workflows/")]
    assert f"из них {len(workflows)} CI-workflow" in text


def test_profile_selection_in_process(tmp_path, monkeypatch):
    profile = _profile_module()
    monkeypatch.delenv(profile.ENV, raising=False)
    pairs = [(None, "ai_ops_kit/engine/ai_ops_run.py"), (None, "rules/ai/x.md"), (None, "agents/a.md"),
             (None, "ai_ops_kit/lifecycle/child_doctor.py")]
    assert profile.select(pairs, KIT, tmp_path) == pairs                    # нет поля — полный, как раньше
    (tmp_path / ".ai-ops.yaml").write_text("install_profile: minimal\n", encoding="utf-8")
    kept = {rel for _, rel in profile.select(pairs, KIT, tmp_path)}
    assert kept == {"rules/ai/x.md", "ai_ops_kit/lifecycle/child_doctor.py"}
    assert not profile.workflows_enabled(tmp_path)
    (tmp_path / ".ai-ops.yaml").write_text("install_profile: minimal\nci_workflows: true\n", encoding="utf-8")
    assert profile.workflows_enabled(tmp_path)
    (tmp_path / ".ai-ops.yaml").write_text("install_profile: tiny\n", encoding="utf-8")
    with pytest.raises(ValueError, match="вне словаря"):
        profile.read(tmp_path)


def test_team_session_brings_its_hook_code(tmp_path):
    profile = _profile_module()
    (tmp_path / ".ai-ops.yaml").write_text("install_profile: minimal\nstandard: {team_session: required}\n", encoding="utf-8")
    assert "templates/runtime/team_hook.py" in profile.entrypoints(tmp_path)
    closure = profile.code_closure(KIT, profile.entrypoints(tmp_path))
    assert len(closure) > len(profile.code_closure(KIT))
    assert {"ai_ops_kit/lifecycle/project_session.py", "ai_ops_kit/lifecycle/project_session_config.py",
            "ai_ops_kit/lifecycle/session_migration_store.py", "ai_ops_kit/lifecycle/session_read_budget.py"} <= closure


def test_update_smoke_validators_are_entrypoints_of_the_minimal_profile():
    """Смоук обновления зовёт эти валидаторы на managed дочки — их код обязан быть в профиле."""
    profile = _profile_module()
    spec = importlib.util.spec_from_file_location("managed_state_under_test", KIT / "installer" / "managed_state.py")
    managed_state = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(managed_state)
    for [name, *_] in managed_state.SMOKE_CHECKS:
        assert f"ai_ops_kit/validation/{name}" in profile.ENTRYPOINTS, name
