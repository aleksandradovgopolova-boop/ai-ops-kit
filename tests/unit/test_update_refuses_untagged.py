"""Обновление не ставит в дочку код с коммита без тега выпуска (#1649).

Было (ии-среда, PR #1338): `update` поставил managed-слой с коммита `3fabca1`, а `installed_version`
остался 4.15.0. CI дочки клонирует кит по тегу `v<installed_version>` и проверяет дочку валидатором
этого тега — код и валидатор из разных версий, PR обновления и каждый следующий PR дочки красные.
Теперь ядро отказывает до любых изменений; осознанный обход — `--allow-untagged`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _installer_helpers import _make_child_repo
from ai_ops_kit.lifecycle import project_session

pytestmark = [pytest.mark.unit, pytest.mark.slow]

KIT = Path(__file__).resolve().parents[2]
ENV = {k: v for k, v in os.environ.items() if k != "AI_OPS_ALLOW_UNTAGGED"}
ENV.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
IGNORE = shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules",
                                ".ruff_cache", "*.pyc", ".hypothesis")


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


@pytest.fixture(scope="module")
def released_kit(tmp_path_factory):
    """Копия кита — git-репозиторий, HEAD которого стоит ровно на теге v<VERSION>."""
    kit = tmp_path_factory.mktemp("kit") / "ai-ops-kit"
    shutil.copytree(KIT, kit, ignore=IGNORE)
    version = (kit / "VERSION").read_text(encoding="utf-8").strip()
    _git(kit, "init", "-q")
    _git(kit, "add", "-A")
    _git(kit, "commit", "-q", "-m", "release", "--no-verify")
    _git(kit, "tag", f"v{version}")
    return kit


def _child(tmp_path, kit):
    root = _make_child_repo(tmp_path / "child")
    r = subprocess.run([sys.executable, str(kit / "installer" / "ai_ops.py"), "init", "."], cwd=root,
                       env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    return root


def _update(root, kit, *flags):
    return subprocess.run([sys.executable, str(kit / "installer" / "ai_ops.py"), "update", "--in-place", *flags],
                          cwd=root, env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=600)


def _snapshot(root):
    return (root / ".ai-ops.yaml").read_bytes(), sorted(
        (p.relative_to(root).as_posix(), p.read_bytes()) for p in (root / ".ai" / "managed").rglob("*") if p.is_file())


def test_update_from_the_release_tag_is_not_refused(tmp_path, released_kit):
    root = _child(tmp_path, released_kit)
    r = _update(root, released_kit)
    assert "ОТКАЗ" not in r.stderr and "не на выпуске" not in r.stderr, r.stderr
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]


def test_update_from_a_commit_past_the_tag_is_refused_and_changes_nothing(tmp_path, released_kit):
    root = _child(tmp_path, released_kit)
    kit = tmp_path / "kit-ahead"
    shutil.copytree(released_kit, kit)
    (kit / "HOTFIX.md").write_text("исправление без выпуска\n", encoding="utf-8")
    _git(kit, "add", "-A")
    _git(kit, "commit", "-q", "-m", "hotfix", "--no-verify")
    before = _snapshot(root)
    r = _update(root, kit)
    assert r.returncode == 2, (r.stdout + r.stderr)[-1500:]
    assert "не на выпуске" in r.stderr and "--allow-untagged" in r.stderr, r.stderr
    assert _snapshot(root) == before

    r = _update(root, kit, "--allow-untagged")
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
    assert "Кит взят с коммита" in r.stderr and "покраснеют" in r.stderr, r.stderr


def test_update_without_any_tag_is_refused(tmp_path, released_kit):
    root = _child(tmp_path, released_kit)
    kit = tmp_path / "kit-untagged"
    shutil.copytree(released_kit, kit)
    version = (kit / "VERSION").read_text(encoding="utf-8").strip()
    _git(kit, "tag", "-d", f"v{version}")
    r = _update(root, kit)
    assert r.returncode == 2 and f"тега v{version} нет" in r.stderr, r.stderr


def test_kit_nested_in_another_repository_is_not_judged_by_its_tags(tmp_path, released_kit, monkeypatch):
    """Кит внутри чужого репозитория (managed-копия в дочке): HEAD и теги — чужие, отказывать по ним нельзя."""
    host = tmp_path / "host"
    host.mkdir()
    _git(host, "init", "-q")
    nested = host / "kit"
    shutil.copytree(released_kit, nested, ignore=shutil.ignore_patterns(".git"))
    _git(host, "add", "-A")
    _git(host, "commit", "-q", "-m", "host", "--no-verify")
    sys.path.insert(0, str(nested / "installer"))
    try:
        import update_ops
        monkeypatch.setattr(update_ops, "_ao", lambda: type("AO", (), {"PKG": nested})())
        assert update_ops._untagged_refusal(False) == (None, None)
    finally:
        sys.path.remove(str(nested / "installer"))
        sys.modules.pop("update_ops", None)


def test_validator_names_a_hook_from_another_kit_version(tmp_path):
    """«нет штатного SessionStart» при изменённой команде вводил в заблуждение: хук есть, но чужой версии."""
    other = {"hooks": [{"type": "command", "command": f"old-command # {project_session.MARKER}"}]}
    for relative in project_session.RUNTIMES.values():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"hooks": {e: [other] for e in project_session.EVENTS}}), encoding="utf-8")
    problems = project_session.configuration_problems(tmp_path)
    hooks = [p for p in problems if "AGENTS.md" not in p and "CLAUDE.md" not in p]
    assert hooks and all("хук изменён или от другой версии Кита" in p for p in hooks), problems
    assert not any("нет штатного" in p for p in problems), problems


def test_validator_still_reports_a_missing_hook(tmp_path):
    for relative in project_session.RUNTIMES.values():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
    problems = project_session.configuration_problems(tmp_path)
    assert any("нет штатного" in p for p in problems), problems
