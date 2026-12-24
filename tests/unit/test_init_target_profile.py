"""init выбирает профиль целевого проекта, а не проекта, из которого его вызвали."""
from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _installer_helpers import _make_child_repo, _run_cli

ROOT = Path(__file__).resolve().parents[2]


def _snapshot(root):
    return {p.relative_to(root).as_posix():
            (p.lstat().st_mode, str(p.readlink()) if p.is_symlink() else
             hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
            for p in root.rglob('*')}


def _managed_names(root):
    managed = root / '.ai/managed'
    return {p.relative_to(managed).as_posix() for p in managed.rglob('*') if p.is_file()}


@pytest.mark.slow
def test_real_init_from_minimal_caller_builds_full_target_and_preserves_caller(tmp_path):
    caller, target, control = (_make_child_repo(tmp_path / n) for n in ('caller', 'target', 'control'))
    env = {k: v for k, v in os.environ.items() if k != 'AI_OPS_INSTALL_PROFILE'}
    env.update(PYTHONDONTWRITEBYTECODE='1', GIT_OPTIONAL_LOCKS='0',
               CODEX_HOME=str(tmp_path / 'private-codex'), AI_OPS_PYTHON=sys.executable)
    first = _run_cli(caller, 'init', str(caller), env=dict(env, AI_OPS_INSTALL_PROFILE='minimal'))
    assert first.returncode == 0, first.stdout + first.stderr
    assert 'install_profile: minimal' in (caller / '.ai-ops.yaml').read_text()
    before = _snapshot(caller)
    result = _run_cli(caller, 'init', str(target), env=env)
    baseline = _run_cli(control, 'init', str(control), env=env)
    assert result.returncode == baseline.returncode == 0, result.stdout + result.stderr
    assert _snapshot(caller) == before
    assert _managed_names(target) == _managed_names(control)
    assert (target / '.ai/managed/ai_ops_kit/cli/ai_ops_cli.py').is_file()
    plan_env = dict(env, PYTHONPATH=str(target / '.ai/managed'), PYTHONIOENCODING='utf-8')
    plan = subprocess.run([sys.executable, str(target / '.ai/managed/ai_ops_kit/cli/ai_ops_cli.py'),
                           'plan', 'Проверить сложение', '--json'], cwd=target, env=plan_env,
                          capture_output=True, encoding='utf-8', timeout=60)
    assert plan.returncode == 0, plan.stdout + plan.stderr


def test_managed_selection_is_explicit_repeatable_and_keeps_default_caller(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('_init_target_profile', ROOT / 'installer/ai_ops.py')
    installer = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, installer)
    spec.loader.exec_module(installer)
    caller, full, minimal = (tmp_path / n for n in ('caller', 'full', 'minimal'))
    for path in (caller, full, minimal): path.mkdir()
    (caller / '.ai-ops.yaml').write_text('install_profile: minimal\npackages: [caller-only]\n')
    (minimal / '.ai-ops.yaml').write_text('install_profile: minimal\npackages: [target-only]\n')
    monkeypatch.setattr(installer, 'REPO_ROOT', caller)
    monkeypatch.setattr(installer, 'CHILD_CONFIG', caller / '.ai-ops.yaml')
    core = installer._core()
    assert core.selected_packages(full) is None
    assert core.selected_packages(minimal) == ['target-only']
    assert core.selected_packages() == ['caller-only']
    delivery = core._load("delivery_ops")
    own_calls, original = [], delivery.package_ownership

    def tracked_ownership():
        own_calls.append(True)
        return original()

    monkeypatch.setattr(delivery, "package_ownership", tracked_ownership)
    first = {rel for _, rel in core.managed_set(full)}
    assert not own_calls  # default has no selection; its declarations are not consulted
    small = {rel for _, rel in core.managed_set(minimal)}
    assert len(own_calls) == 1  # explicit selection still expands the ownership map
    assert 'ai_ops_kit/cli/ai_ops_cli.py' in first - small
    hook_files = {'templates/runtime/lint_hook.py', 'templates/lint/profiles.yaml',
                  'ai_ops_kit/shared/project_detector.py'}
    assert hook_files <= small <= first
    assert {rel for _, rel in core.managed_set(full)} == first
    assert len(own_calls) == 1
    assert {rel for _, rel in core.managed_set()} == small
    assert len(own_calls) == 2
    (caller / '.ai-ops.yaml').write_text('install_profile: minimal\npackages: [caller-only]\nstandard: {lint_hook: off}\n')
    assert {rel for _, rel in core.managed_set()} == small - hook_files
    assert {rel for _, rel in core.managed_set(minimal)} == small
    assert installer.REPO_ROOT == caller and installer.CHILD_CONFIG == caller / '.ai-ops.yaml'


@pytest.mark.slow
def test_real_init_keeps_explicit_minimal_target_from_full_caller(tmp_path):
    caller, target = (_make_child_repo(tmp_path / n) for n in ('caller', 'minimal-target'))
    (caller / '.ai-ops.yaml').write_text('install_profile: full\n')
    (target / '.ai-ops.yaml').write_text('install_profile: minimal\n')
    before = _snapshot(caller)
    env = {k: v for k, v in os.environ.items() if k != 'AI_OPS_INSTALL_PROFILE'}
    env.update(PYTHONDONTWRITEBYTECODE='1', GIT_OPTIONAL_LOCKS='0',
               CODEX_HOME=str(tmp_path / 'private-codex'))
    result = _run_cli(caller, 'init', str(target), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _snapshot(caller) == before
    assert (target / '.ai-ops.yaml').read_text() == 'install_profile: minimal\n'
    assert (target / '.ai/managed/rules/quality/TestingStrategy.md').is_file()
    assert not (target / '.ai/managed/ai_ops_kit/cli/ai_ops_cli.py').exists()


def test_invalid_target_config_is_not_replaced_with_caller_config(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('_init_target_bad_config', ROOT / 'installer/ai_ops.py')
    installer = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, installer)
    spec.loader.exec_module(installer)
    (tmp_path / '.ai-ops.yaml').write_text('packages: [broken\n')
    with pytest.raises(installer.ChildConfigError, match='невалидный YAML'):
        installer._core().managed_set(tmp_path)
