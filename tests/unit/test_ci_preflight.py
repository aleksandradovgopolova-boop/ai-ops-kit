"""Native needs and one owner for cheap checks; fixtures execute the real pytest command."""
from __future__ import annotations

import copy
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FILES = ['tests/unit/test_module_size.py', 'tests/unit/test_validate_func_size.py',
         'tests/unit/test_swallowed_exceptions.py']
DEPENDENTS = ('quality', 'clean-install', 'upgrade-path', 'pipeline-e2e')
CONDITIONS = {
    'quality': "github.event_name != 'pull_request' || github.event.pull_request.draft == false",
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


def test_macos_smoke_is_separate_visible_and_not_a_merge_or_release_gate():
    package = workflow()
    mac = workflow('macos-compatibility')
    assert 'smoke-macos' not in package['jobs']
    assert set(mac['jobs']) == {'smoke-macos'}
    assert mac[True]['pull_request'] == package[True]['pull_request']
    assert mac[True]['push'] == package[True]['push']
    assert 'workflow_call' not in mac[True]
    assert 'macos-compatibility' not in workflow('runner-retry')[True]['workflow_run']['workflows']
    job = mac['jobs']['smoke-macos']
    assert job['runs-on'] == 'macos-latest'
    assert job['if'] == CONDITIONS['quality']
    assert job['timeout-minutes'] == 10
    assert not job.get('continue-on-error')
    assert job['steps'][-1]['run'] == 'python3 -m pytest -m critical_path -q'
    assert 'with' not in workflow('release')['jobs']['full-gate']
    policy = json.loads((ROOT / 'quality/premerge-checks.json').read_text())
    assert not any('smoke-macos' in names for names in policy.values())
    assert 'smoke-macos' not in (ROOT / 'quality/required-contexts.yaml').read_text()


def test_required_quality_groups_have_bounded_execution_and_diagnostic_output():
    job = workflow()['jobs']['quality']
    assert job['timeout-minutes'] == "${{ startsWith(matrix.group, 'fast-') && 15 || 35 }}"
    assert not job.get('continue-on-error')
    for entry in job['strategy']['matrix']['include']:
        if entry['group'].startswith('fast-'):
            assert '-o faulthandler_timeout=60 ' in (ROOT / entry['script']).read_text()


def test_every_pr_and_package_job_has_a_finite_execution_budget():
    for name in ('package-quality', 'pr-smoke', 'docs', 'uv-pilot', 'macos-compatibility'):
        for job in workflow(name)['jobs'].values():
            budget = job['timeout-minutes']
            if isinstance(budget, int):
                assert 0 < budget <= 35
            else:
                assert budget == "${{ startsWith(matrix.group, 'fast-') && 15 || 35 }}"


def test_runner_retry_rejects_timeouts_and_only_retries_unassigned_cancellations():
    script = workflow('runner-retry')['jobs']['retry']['steps'][0]['run']
    assert 'select(.conclusion != "success" and .conclusion != "skipped")' in script
    assert '.status == "completed" and .conclusion == "cancelled"' in script
    assert '(.steps | length) == 0 and (.runner_id // 0) == 0 then 0 else 1 end' in script
    assert "'$1 != 0 {found=1} END {exit !found}'" in script


@pytest.mark.skipif(shutil.which('jq') is None, reason='jq is shipped on GitHub Linux runners')
def test_runner_retry_classifies_real_job_payloads():
    script = workflow('runner-retry')['jobs']['retry']['steps'][0]['run']
    command = shlex.split(script.split('> failed.tsv', 1)[0].replace('\\\n', ' '))
    expression = command[command.index('--jq') + 1]
    jobs = [dict(name=name, status='completed', conclusion=outcome, steps=steps, runner_id=runner)
            for name, outcome, steps, runner in (
                ('unassigned', 'cancelled', [], 0), ('assigned', 'cancelled', [], 42),
                ('timeout', 'timed_out', [], 0), ('test_failure', 'failure', [{}], 42),
                ('other_failure', 'failure', [], 0), ('green', 'success', [], 0),
                ('downstream', 'skipped', [], 0))]
    result = subprocess.run(['jq', '-r', expression], input=json.dumps({'jobs': jobs}),
                            capture_output=True, text=True, check=True, timeout=10)
    assert result.stdout.splitlines() == ['0\tunassigned', '1\tassigned', '1\ttimeout',
                                         '1\ttest_failure', '1\tother_failure']
