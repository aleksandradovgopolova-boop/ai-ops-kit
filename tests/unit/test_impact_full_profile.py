"""Настоящий CLI subprocess: профиль, отказ и отсутствие эффектов plan-only."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

KIT = Path(__file__).resolve().parents[2]


@pytest.fixture
def child(tmp_path):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=Fixture',
                    '-c', 'user.email=fixture@example.invalid', 'commit',
                    '--allow-empty', '-qm', 'fixture'], check=True)
    risk = tmp_path / '.github/workflows/check.yml'
    risk.parent.mkdir(parents=True)
    risk.write_text('name: risk\n', encoding="utf-8")
    script = tmp_path / 'scripts/check-full.sh'
    script.parent.mkdir()
    script.write_text('printf "%s\\n" "$@" > selected-profile.txt\nexit "${FIXTURE_EXIT:-0}"\n', encoding="utf-8")
    return tmp_path


def cli(child, intent, *extra, exit_code=0):
    return subprocess.run([sys.executable, '-m', 'ai_ops_kit.devtools.impact_check_cli',
                           '--root', str(child), '--intent', intent, *extra],
                          cwd=KIT, text=True, capture_output=True, timeout=20,
                          env={**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null',
                               'FIXTURE_EXIT': str(exit_code), 'PYTHONDONTWRITEBYTECODE': '1'})


@pytest.mark.parametrize('intent', ['draft', 'ready_for_review', 'merge_candidate'])
def test_ordinary_full_fallback_executes_existing_pr_profile(child, intent):
    result = cli(child, intent)
    actual = (child / 'selected-profile.txt').read_text(encoding="utf-8").splitlines()
    assert actual == ['--pr']  # Real script effect precedes the policy assertion.
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['full_command'] is True
    assert json.loads(result.stdout)['full_profile'] == 'pr-current-python'
    assert json.loads(result.stdout)['full_argv'] == ['bash', 'scripts/check-full.sh', '--pr']


def test_release_full_fallback_keeps_default_nightly_profile(child):
    result = cli(child, 'release_candidate')
    assert (child / 'selected-profile.txt').is_file()
    assert (child / 'selected-profile.txt').read_text(encoding="utf-8").strip() == ''
    assert result.returncode == 0
    assert json.loads(result.stdout)['full_profile'] == 'full-current-python'
    assert json.loads(result.stdout)['full_argv'] == ['bash', 'scripts/check-full.sh']


def test_failed_full_fallback_propagates_exit_code(child):
    result = cli(child, 'draft', exit_code=7)
    assert (child / 'selected-profile.txt').read_text(encoding="utf-8").strip() == '--pr'
    assert result.returncode == 7


def test_plan_only_does_not_execute_full_profile(child):
    result = cli(child, 'merge_candidate', '--plan-only')
    assert result.returncode == 0
    assert json.loads(result.stdout)['full_command'] is True
    assert json.loads(result.stdout)['full_profile'] == 'pr-current-python'
    assert json.loads(result.stdout)['full_argv'] == ['bash', 'scripts/check-full.sh', '--pr']
    assert not (child / 'selected-profile.txt').exists()


@pytest.mark.parametrize('has_base', [True, False])
def test_default_fast_check_uses_branch_diff_or_refuses_unknown_base(child, has_base):
    for name in ('check-fast.sh', 'warn-path-belt.sh'):
        shutil.copy2(KIT / 'scripts' / name, child / 'scripts' / name)
    if has_base:
        subprocess.run(['git', 'update-ref', 'refs/remotes/origin/main', 'HEAD'], cwd=child, check=True)
    subprocess.run(['git', 'add', '.'], cwd=child, check=True)
    subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    'commit', '-qm', 'branch changes'], cwd=child, check=True)
    result = subprocess.run(['bash', 'scripts/check-fast.sh'], cwd=child, capture_output=True,
                            text=True, timeout=20, env={**os.environ, 'PYTHON': sys.executable,
                            'PYTHONPATH': str(KIT), 'PYTHONDONTWRITEBYTECODE': '1'})
    if has_base:
        assert result.returncode == 0, result.stderr
        assert '.github/workflows/check.yml' in json.loads(result.stdout)['changed_files']
        assert (child / 'selected-profile.txt').read_text(encoding="utf-8").strip() == '--pr'
    else:
        assert result.returncode == 2
        assert 'Cannot determine complete change scope' in result.stderr
        assert not (child / 'selected-profile.txt').exists()
