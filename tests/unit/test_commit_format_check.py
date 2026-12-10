"""Merge commits must not block conventional-commit gate on PR branches."""
from __future__ import annotations

import os
import subprocess

import pytest

from ai_ops_kit.devtools import commit_format_check as cfc


def _repo(tmp_path, messages: list[str]):
    env = dict(
        os.environ,
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@t",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@t",
    )
    subprocess.run(["git", "init", "-b", "main", str(tmp_path)], check=True, env=env, capture_output=True)
    for msg in messages:
        subprocess.run(
            ["git", "-C", str(tmp_path), "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", msg],
            check=True,
            env=env,
            capture_output=True,
        )
    return env


def test_merge_commit_in_range_is_skipped(tmp_path, monkeypatch):
    """Merge-коммит в диапазоне не красит гейт; обычные коммиты по-прежнему проверяются."""
    env = _repo(tmp_path, ["chore: base"])
    base = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True, env=env).strip()
    subprocess.run(["git", "-C", str(tmp_path), "checkout", "-q", "-b", "side"], check=True, env=env, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "feat: side"],
        check=True,
        env=env,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(tmp_path), "checkout", "-q", "main"], check=True, env=env, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "-c", "commit.gpgsign=false", "merge", "side", "-m", "merge: branch side"],
        check=True,
        env=env,
        capture_output=True,
    )
    cz_calls: list[list[str]] = []
    real_run = subprocess.run

    def fake_run(cmd, **kwargs):
        if cmd[:2] == ["cz", "check"]:
            cz_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    rc = cfc.check_rev_range(f"{base}..HEAD", root=tmp_path)
    assert rc == 0
    assert len(cz_calls) == 1


def test_non_merge_commit_is_checked(tmp_path, monkeypatch):
    env = _repo(tmp_path, ["chore: base", "feat: work"])
    base = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD^"], text=True, env=env).strip()
    cz_calls: list[list[str]] = []
    real_run = subprocess.run

    def fake_run(cmd, **kwargs):
        if cmd[:2] == ["cz", "check"]:
            cz_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    rc = cfc.check_rev_range(f"{base}..HEAD", root=tmp_path)
    assert rc == 0
    assert len(cz_calls) == 1
    assert cz_calls[0][:3] == ["cz", "check", "--rev-range"]