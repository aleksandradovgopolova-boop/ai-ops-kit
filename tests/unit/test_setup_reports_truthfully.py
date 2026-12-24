"""setup не выдаёт неполную установку за успех и доводит прерванную (#1634, ревью 4.15.0, R4, R5).

Было: setup считал код 1 от init «уже установлено» — но 1 даёт и любое необработанное исключение
Python, поэтому при сбое init печаталось «завершена». Повтор после прерывания упирался в «managed-зона
уже есть» и не доустанавливал, а doctor не замечал, что хуков и навыков в `.claude` нет.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _installer_helpers import _make_child_repo, _run_cli

pytestmark = [pytest.mark.unit, pytest.mark.slow]

KIT = Path(__file__).resolve().parents[2]
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
STEPS = ("write_checksums", "write_provenance", "deliver_assets", "sync_skills", "materialize_runtime")
FAULTY_INIT = """
import sys
sys.path.insert(0, sys.argv[1])
import ai_ops
def boom(*args, **kwargs):
    raise RuntimeError("инъекция сбоя")
setattr(ai_ops._core(), sys.argv[2], boom)
sys.exit(ai_ops.main(["ai_ops.py", "init", sys.argv[3]]))
"""


def _layer(root):
    sys.path.insert(0, str(KIT))
    from ai_ops_kit.lifecycle import child_doctor
    return {c["check"]: c for c in child_doctor._layer_checks(Path(root))}


def _complete(root):
    checks = _layer(root)
    return all(checks[name]["ok"] for name in ("установка завершена", "слой Claude Code доставлен")), checks


def test_setup_with_failing_init_is_not_reported_complete_and_rerun_finishes(tmp_path):
    root = _make_child_repo(tmp_path / "child")
    (root / ".claude").write_text("не каталог: init упадёт на доставке слоя\n", encoding="utf-8")
    first = _run_cli(root, "setup", ".", env=ENV)
    out = first.stdout + first.stderr
    assert first.returncode != 0, out
    assert "НЕ завершена" in out and "повторите `ai-ops setup" in out
    assert "managed-зона уже была" not in out

    (root / ".claude").unlink()
    second = _run_cli(root, "setup", ".", env=ENV)
    out = second.stdout + second.stderr
    assert second.returncode == 0, out[-2000:]
    assert "прервана — довожу" in out
    ok, checks = _complete(root)
    assert ok, checks


@pytest.mark.parametrize("step", STEPS)
def test_rerun_after_failure_at_each_init_step_completes(tmp_path, step):
    root = _make_child_repo(tmp_path / "child")
    script = tmp_path / "faulty_init.py"
    script.write_text(FAULTY_INIT, encoding="utf-8")
    broken = subprocess.run([sys.executable, str(script), str(KIT / "installer"), step, str(root)],
                            cwd=root, env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert broken.returncode not in (0, 3), broken.stdout + broken.stderr
    assert not _complete(root)[0]                      # doctor видит неполную установку

    again = _run_cli(root, "init", ".", env=ENV)
    assert again.returncode == 0, (again.stdout + again.stderr)[-2000:]
    ok, checks = _complete(root)
    assert ok, checks
    third = _run_cli(root, "init", ".", env=ENV)
    assert third.returncode == 3 and "уже существует" in third.stdout


def test_doctor_is_red_without_promised_claude_hooks_and_skills(tmp_path):
    root = _make_child_repo(tmp_path / "child")
    assert _run_cli(root, "init", ".", env=ENV).returncode == 0
    assert _complete(root)[0]
    for rel in ("templates/runtime/lint_hook.py", "templates/lint/profiles.yaml"):
        path = root / ".ai/managed" / rel
        content = path.read_bytes()
        path.unlink()  # a registered hook without its file is not a functioning hook
        check = _layer(root)["слой Claude Code доставлен"]
        assert check["ok"] is False and rel in check["detail"]
        path.write_bytes(content)
    settings = root / ".claude" / "settings.json"
    doc = json.loads(settings.read_text(encoding="utf-8"))
    doc.get("hooks", {}).pop("PostToolUse", None)
    settings.write_text(json.dumps(doc), encoding="utf-8")
    checks = _layer(root)
    assert checks["слой Claude Code доставлен"]["ok"] is False
    assert "хука линта" in checks["слой Claude Code доставлен"]["detail"]

    settings.unlink()
    shutil.rmtree(root / ".claude" / "skills")
    detail = _layer(root)["слой Claude Code доставлен"]["detail"]
    assert "навыки кита не доставлены" in detail and "не читается" in detail


def test_lint_hook_off_is_not_demanded(tmp_path):
    root = _make_child_repo(tmp_path / "child")
    assert _run_cli(root, "init", ".", env=ENV).returncode == 0
    cfg = root / ".ai-ops.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    import yaml
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data.setdefault("standard", {})["lint_hook"] = "off"
    cfg.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    (root / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    for rel in ("templates/runtime/lint_hook.py", "templates/lint/profiles.yaml"):
        (root / ".ai/managed" / rel).unlink()
    assert _layer(root)["слой Claude Code доставлен"]["ok"] is True
