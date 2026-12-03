"""Трата сессии не уезжает в историю дочки (#1631, ревью 4.15.0, R2).

`.ai/runtime/process-spend.yaml` хранит id сессии Claude Code и её расход. Файла не было в правилах
игнорирования, и `git add -A` уносил его в коммиты дочки. Правило живёт в собственном
`.ai/runtime/.gitignore`: корневой `.gitignore` — документ владельца, и миграция сессий при обновлении
отказывает на любой его правке. Уже закоммиченный файл обновление убирает из индекса.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PKG / "installer"))

SPEND = ".ai/runtime/process-spend.yaml"


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout


def _child(tmp_path, gitignore):
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "T"]):
        _git(tmp_path, *args)
    (tmp_path / ".ai/runtime").mkdir(parents=True)
    (tmp_path / SPEND).write_text("session_id: x\nsession_total: 3280000\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text(gitignore, encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "старая дочка: трата сессии в истории")
    return tmp_path


def test_fresh_install_ignores_session_spend(tmp_path):
    from ai_ops import ensure_gitignore
    _git(tmp_path, "init", "-q")
    (tmp_path / ".ai/runtime").mkdir(parents=True)
    (tmp_path / SPEND).write_text("x: 1\n", encoding="utf-8")
    ensure_gitignore(tmp_path)
    assert _git(tmp_path, "check-ignore", SPEND).strip() == SPEND


def test_update_untracks_spend_and_leaves_owner_gitignore_alone(tmp_path):
    from ai_ops import ensure_gitignore, _GITIGNORE_MARK, _GITIGNORE_RULES
    owner = f"node_modules/\n{_GITIGNORE_MARK}\n{_GITIGNORE_RULES.strip()}\n"
    root = _child(tmp_path, owner)
    assert ensure_gitignore(root) == "present"
    assert (root / ".gitignore").read_text(encoding="utf-8") == owner, "правка корневого .gitignore владельца"
    assert _git(root, "ls-files", SPEND) == "", "файл остался в индексе"
    assert (root / SPEND).is_file(), "рабочую копию трогать нельзя"
    assert _git(root, "check-ignore", SPEND).strip() == SPEND


def test_runtime_rule_is_idempotent_and_keeps_other_lines(tmp_path):
    from ai_ops import ensure_runtime_gitignore
    _git(tmp_path, "init", "-q")
    rules = tmp_path / ".ai/runtime/.gitignore"
    rules.parent.mkdir(parents=True)
    rules.write_text("local.txt", encoding="utf-8")
    assert ensure_runtime_gitignore(tmp_path) == "created"
    assert ensure_runtime_gitignore(tmp_path) == "present"
    assert rules.read_text(encoding="utf-8") == "local.txt\nprocess-spend.yaml\n"
