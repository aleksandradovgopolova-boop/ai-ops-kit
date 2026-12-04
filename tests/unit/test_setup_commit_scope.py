"""Коммит setup — ровно файлы установки, правки владельца не забирает (#1635, ревью 4.15.0, R12).

Было: коммит собирался по списку путей `_KIT_PATHS`. Хуки `.claude/settings.json` и `.codex/hooks.json`,
обёртка `./ai-ops` и общий вход `AGENTS.md` оставались незакоммиченными, а незакоммиченная правка
владельца в `.claude/commands/` уходила в коммит кита.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

from _installer_helpers import _make_child_repo, _run_cli

pytestmark = [pytest.mark.unit, pytest.mark.slow]

KIT = Path(__file__).resolve().parents[2]
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", check=True).stdout


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    root = _make_child_repo(tmp_path_factory.mktemp("s") / "child")
    (root / "src" / "calc.py").write_text("def add(a, b):\n    return a + b  # правка владельца\n", encoding="utf-8")
    (root / "notes.md").write_text("черновик владельца\n", encoding="utf-8")
    (root / ".claude" / "commands").mkdir(parents=True)
    (root / ".claude" / "commands" / "mine.md").write_text("команда владельца\n", encoding="utf-8")
    head = _git(root, "rev-parse", "HEAD").strip()
    r = _run_cli(root, "setup", ".", env=ENV, timeout=600)
    out = r.stdout + r.stderr
    commits = _git(root, "rev-list", f"{head}..HEAD").split()
    files = set(_git(root, "show", "--name-only", "--format=", commits[-1]).split()) if commits else set()
    return root, out, commits, files


def test_owner_edits_made_before_setup_stay_uncommitted(installed):
    root, out, commits, files = installed
    assert len(commits) == 1, out[-2000:]
    assert not {"src/calc.py", "notes.md", ".claude/commands/mine.md"} & files, sorted(files)
    status = _git(root, "status", "--porcelain", "--untracked-files=all")
    for path in ("src/calc.py", "notes.md", ".claude/commands/mine.md"):
        assert path in status, status


def test_setup_warns_about_the_dirty_tree(installed):
    _root, out, _commits, _files = installed
    assert "незакоммиченные правки (3" in out and "не закоммитит" in out, out[-2000:]


def test_everything_the_installer_wrote_is_in_the_commit(installed):
    root, out, _commits, files = installed
    for path in (".ai-ops.yaml", ".claude/settings.json", ".codex/hooks.json", "CLAUDE.md", "ai-ops", ".github/workflows/ai-ops-validate.yml"):
        assert path in files, (path, sorted(f for f in files if not f.startswith(".ai/managed/")))
    assert any(f.startswith(".ai/managed/") for f in files)
    left = [line for line in _git(root, "status", "--porcelain", "--untracked-files=all").splitlines()
            if line[3:] not in {"src/calc.py", "notes.md", ".claude/commands/mine.md"}]
    assert not left, left


def test_scope_excludes_paths_dirty_before_install():
    spec = importlib.util.spec_from_file_location("setup_commit_under_test", KIT / "installer" / "setup_commit.py")
    setup_commit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup_commit)
    before = {"src/a.py", ".ai/project/mine.md"}
    after_init = before | {".claude/settings.json", "AGENTS.md"}
    now = after_init | {".ai/project/draft.md", "planning/plan.md"}
    assert setup_commit.scope(before, after_init, now) == [".ai/project/draft.md", ".claude/settings.json", "AGENTS.md"]
