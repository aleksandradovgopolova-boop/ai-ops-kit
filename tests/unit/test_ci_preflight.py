"""Native needs and one owner for cheap checks; fixtures execute the real pytest command."""
from __future__ import annotations

import copy
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FILES = ['tests/unit/test_module_size.py', 'tests/unit/test_validate_func_size.py',
         'tests/unit/test_swallowed_exceptions.py']
DEPENDENTS = ('quality', 'clean-install', 'upgrade-path', 'pipeline-e2e', 'smoke-macos')
CONDITIONS = {
    'quality': "github.event_name != 'pull_request' || github.event.pull_request.draft == false",
    'smoke-macos': "(github.event_name != 'pull_request' || github.event.pull_request.draft == false) && !inputs.skip_advisory_macos",
}


def workflow(name='package-quality'):
    return yaml.safe_load((ROOT / f'.github/workflows/{name}.yml').read_text(encoding='utf-8'))


def preflight_step(data):
    matches = [s for s in data['jobs']['lint']['steps'] if all(f in s.get('run', '') for f in FILES)]
    assert len(matches) == 1, 'три ратчета должны иметь один pytest-owner в lint'
    step, = matches
    assert 'if' not in step and not step.get('continue-on-error')
    assert shlex.split(step['run']) == ['python3', '-m', 'pytest', *FILES, '-q']
    return step


def assert_dependencies(data):
    lint = data['jobs']['lint']
    assert 'if' not in lint and not lint.get('continue-on-error') and not lint.get('needs')
    for name in DEPENDENTS:
        job = data['jobs'][name]
        assert job.get('needs') == 'lint', f'{name}: дорогой job не ждёт lint'
        if name in CONDITIONS:
            assert job.get('if') == CONDITIONS[name], f'{name}: изменено условие применения'
        else:
            assert 'if' not in job, f'{name}: проверка пропущена или обходит lint'
    checkout = next(s for s in lint['steps'] if 'actions/checkout@' in s.get('uses', ''))
    assert checkout.get('with', {}).get('fetch-depth') == 0
    preflight_step(data)


def test_real_workflows_wait_for_preflight_without_new_jobs_or_conditions():
    data = workflow()
    assert_dependencies(data)
    assert set(data['jobs']) == set(DEPENDENTS) | {'lint', 'security-scan', 'delivered-footprint'}
    assert data['jobs']['quality']['if'] == "github.event_name != 'pull_request' || github.event.pull_request.draft == false"
    assert data['jobs']['smoke-macos']['if'] == (
        "(github.event_name != 'pull_request' || github.event.pull_request.draft == false) && !inputs.skip_advisory_macos")
    smoke = workflow('pr-smoke')['jobs']
    assert smoke['windows-team-hook']['needs'] == 'smoke'
    assert smoke['windows-team-hook']['if'] == smoke['smoke']['if']


@pytest.mark.parametrize('name', DEPENDENTS)
@pytest.mark.parametrize('damage', ['missing-edge', 'always', 'failure', 'not-cancelled', 'false'])
def test_guard_rejects_starting_expensive_job_after_failed_preflight(name, damage):
    data = copy.deepcopy(workflow())
    if damage == 'missing-edge':
        data['jobs'][name].pop('needs')
    else:
        data['jobs'][name]['if'] = {'always': 'always()', 'failure': 'failure()',
                                  'not-cancelled': '!cancelled()', 'false': False}[damage]
    with pytest.raises(AssertionError):
        assert_dependencies(data)


@pytest.mark.parametrize('damage,value', [('if', True), ('if', False), ('continue-on-error', True)])
def test_guard_rejects_optional_preflight(damage, value):
    data = copy.deepcopy(workflow())
    data['jobs']['lint'][damage] = value
    with pytest.raises(AssertionError):
        assert_dependencies(data)


def test_guards_reject_missing_or_conditional_ratchet_owner():
    for damage in ('missing', 'conditional', 'false-condition', 'extra-selector'):
        data = copy.deepcopy(workflow())
        step = preflight_step(data)
        if damage == 'missing':
            data['jobs']['lint']['steps'].remove(step)
        elif damage in ('conditional', 'false-condition'):
            step['if'] = 'false' if damage == 'conditional' else False
        else:
            step['run'] += ' -k harmless'
        with pytest.raises(AssertionError):
            preflight_step(data)


@pytest.fixture(scope='module')
def corpus(tmp_path_factory):
    """Read-only shared objects, separate checkout: mutations never touch the working tree."""
    root = tmp_path_factory.mktemp('preflight') / 'repo'
    subprocess.run(['git', 'clone', '--shared', '--no-hardlinks', '--quiet', str(ROOT), str(root)],
                   check=True, capture_output=True, timeout=90)
    base = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'origin/main'], text=True).strip()
    subprocess.run(['git', '-C', str(root), 'update-ref', 'refs/remotes/origin/main', base],
                   check=True, capture_output=True, timeout=10)
    return root


@pytest.mark.parametrize('mode', ['clean', 'swallowed', 'oversized'])
def test_actual_preflight_passes_clean_repo_and_refuses_real_defects(corpus, mode):
    argv = shlex.split(preflight_step(workflow())['run'])
    argv[0] = sys.executable
    witness = corpus / 'ai_ops_kit/preflight_fixture.py'
    baselines = {p: p.read_bytes() for p in (corpus / 'packages').glob('*baseline.yaml')}
    payload = {'swallowed': 'try:\n    value = 1\nexcept ValueError:\n    pass\n',
               'oversized': 'VALUE = 1\n' * 701}.get(mode)
    if payload is not None:
        witness.write_text(payload, encoding='utf-8')
        assert witness.read_text(encoding='utf-8') == payload
    try:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTEST_ADDOPTS='')
        result = subprocess.run(argv, cwd=corpus, env=env, text=True, capture_output=True, timeout=90)
        output = result.stdout + result.stderr
        assert {p: p.read_bytes() for p in baselines} == baselines
        if mode == 'clean':
            assert result.returncode == 0 and 'skipped' not in output, output
        else:
            assert result.returncode != 0 and 'failed' in output, output
            assert ('SWALLOWED-EXCEPTIONS-FAIL' if mode == 'swallowed' else 'preflight_fixture.py') in output
            assert witness.read_text(encoding='utf-8') == payload
    finally:
        witness.unlink(missing_ok=True)
