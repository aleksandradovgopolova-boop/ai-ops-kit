"""Трата сессии не уезжает в историю дочки (#1631, ревью 4.15.0, R2).

`.ai/runtime/process-spend.yaml` хранит id сессии Claude Code и её расход. Файл не был в правилах
`.gitignore`, и `git add -A` уносил его в коммиты дочки. Для дочек, где он уже закоммичен, строки в
`.gitignore` мало: обновление убирает файл из индекса, рабочая копия остаётся.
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
    if gitignore is not None:
        (tmp_path / ".gitignore").write_text(gitignore, encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "старая дочка: трата сессии в истории")
    return tmp_path


def test_fresh_rules_ignore_session_spend(tmp_path):
    from ai_ops import ensure_gitignore
    tmp_path.joinpath(".ai/runtime").mkdir(parents=True)
    (tmp_path / SPEND).write_text("x: 1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    assert ensure_gitignore(tmp_path) == "created"
    assert _git(tmp_path, "check-ignore", SPEND).strip() == SPEND


def test_update_untracks_spend_in_child_with_old_kit_block(tmp_path):
    from ai_ops import ensure_gitignore, _GITIGNORE_MARK
    root = _child(tmp_path, f"{_GITIGNORE_MARK}\n.ai/worktrees/\n")
    assert ensure_gitignore(root) == "appended"
    assert SPEND in (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert _git(root, "ls-files", SPEND) == "", "файл остался в индексе"
    assert (root / SPEND).is_file(), "рабочую копию трогать нельзя"
    assert ensure_gitignore(root) == "present"


def test_update_untracks_spend_in_child_without_kit_block(tmp_path):
    from ai_ops import ensure_gitignore
    root = _child(tmp_path, "node_modules/\n")
    assert ensure_gitignore(root) == "appended"
    assert _git(root, "ls-files", SPEND) == ""
    assert (root / ".gitignore").read_text(encoding="utf-8").startswith("node_modules/\n")
