"""Собственный исполнитель кита заморожен (#1630, решение #1629, ревью 4.15.0 R1).

Было: `claude` в PATH -> автовыбор `claude-cli` -> «API-ключ не нужен» -> отказ на первом вызове
модели (runtime не квалифицирован, #1476), а в репозитории оставались рабочая копия, ветка и
заблокированная работа. Стало: без явного согласия на эксперимент `run --execute` отказывает ДО
любых действий и отправляет задачу агенту, правила кита для которого уже подключены.
"""
from __future__ import annotations

import contextlib
import io
import os
import subprocess

import pytest

from ai_ops_kit.engine.ai_ops_run_lifecycle import live_provider_refusal
from ai_ops_kit.providers import orchestrator_providers as op

AUTO = {op.PROVIDER_AUTORESOLVE_ENV: "1"}


def _has_claude(_name, path=None):
    return "/usr/local/bin/claude"


def test_claude_in_path_is_not_chosen_without_experiment():
    res = op.resolve_provider(None, ".", env=dict(AUTO), which=_has_claude)
    assert res["provider"] == "mock" and res["source"] == "fallback"
    assert res["warning"] == op.EXECUTOR_FROZEN_HINT
    assert "API-ключ не нужен" not in res["reason"]
    assert any(op.CLAUDE_CLI_EXPERIMENTAL_ENV in line for line in res["checked"])


def test_experiment_keeps_the_old_mechanics():
    env = dict(AUTO, **{op.CLAUDE_CLI_EXPERIMENTAL_ENV: "1"})
    assert op.resolve_provider(None, ".", env=env, which=_has_claude)["provider"] == "claude-cli"


def test_api_key_provider_still_wins(tmp_path):
    (tmp_path / ".ai-ops.yaml").write_text("providers:\n  default: anthropic\n", encoding="utf-8")
    env = dict(AUTO, ANTHROPIC_API_KEY="k")
    assert op.resolve_provider(None, tmp_path, env=env, which=_has_claude)["provider"] == "anthropic"


def test_refusal_sends_the_task_to_the_agent():
    res = op.resolve_provider(None, ".", env=dict(AUTO), which=_has_claude)
    text = live_provider_refusal(res, None)
    assert text and "агенту" in text and "Ничего не создано" in text


def test_explicit_claude_cli_is_marked_experimental():
    res = op.resolve_provider("claude-cli", ".", env=dict(AUTO), which=_has_claude)
    assert res["provider"] == "claude-cli"
    assert any("экспериментальный" in line for line in res["checked"])


@pytest.mark.slow
def test_run_execute_leaves_nothing_behind(tmp_path, monkeypatch):
    """Сквозной сценарий ревью: дочка, `claude` в PATH, ключей нет, `run --execute`."""
    from ai_ops_kit.cli import ai_ops_cli
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "claude"
    fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    repo = tmp_path / "child"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
                 ("add", "-A"), ("commit", "-q", "-m", "init")):
        subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv(op.PROVIDER_AUTORESOLVE_ENV, "1")
    for name in (op.CLAUDE_CLI_EXPERIMENTAL_ENV, op.CLAUDE_BIN_ENV, *op.PROVIDER_KEY_ENV.values()):
        monkeypatch.delenv(name, raising=False)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        rc = ai_ops_cli.main(["run", "добавить вычитание", str(repo), "--execute", "--signals",
                              '{"task_type":"QUICK","size":"small","risk":"low","affected_areas":["core"]}'])
    assert rc == 2, out.getvalue()
    assert "агенту" in out.getvalue()
    assert not (repo / ".ai" / "worktrees").exists(), "осталась рабочая копия прогона"
    branches = subprocess.run(["git", "-C", str(repo), "branch", "--list", "ai-ops/*"],
                              capture_output=True, text=True).stdout
    assert branches.strip() == "", f"осталась ветка прогона: {branches}"
    assert not (repo / ".ai" / "runtime" / "active-work.yaml").exists(), "осталась заблокированная работа"
