"""Общий набор имеет одного владельца; smoke проверяет только данные события PR."""
from __future__ import annotations

import copy
import re
import shlex
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PREFLIGHT_TESTS = ['tests/unit/test_module_size.py', 'tests/unit/test_validate_func_size.py',
                   'tests/unit/test_swallowed_exceptions.py']

EVENT_TESTS = {
    'PR_TITLE_CHECK': 'tests/contracts/test_pr_title_is_conventional.py',
    'DCO_CHECK': 'tests/contracts/test_dco_signed_off.py',
}


def _workflow():
    return yaml.safe_load((ROOT / '.github/workflows/pr-smoke.yml').read_text(encoding='utf-8'))


def _assert_event_only_smoke(workflow):
    seen = set()
    for step in workflow['jobs']['smoke']['steps']:
        command = step.get('run', '')
        if not re.search(r'\b(?:-m\s+pytest|pytest(?:\s|$))', command):
            continue
        keys = set(step.get('env', {})) & EVENT_TESTS.keys()
        assert len(keys) == 1, 'общие тесты уже принадлежат quality, а smoke — только событию PR'
        key = next(iter(keys))
        assert str(step['env'][key]) == '1'
        assert step['if'] == "github.event_name == 'pull_request'"
        assert shlex.split(command) == ['python3', '-m', 'pytest', EVENT_TESTS[key], '-q']
        assert key not in seen, 'проверка события исполняется дважды'
        seen.add(key)
    assert seen == EVENT_TESTS.keys(), 'потеряна проверка заголовка или DCO'


def test_smoke_has_only_event_bound_tests():
    _assert_event_only_smoke(_workflow())


@pytest.mark.parametrize('command', [
    'python3 -m pytest tests/contracts/ -m critical_path',
    'python3 -m pytest tests/unit/test_orchestrator.py -m "not slow"',
])
def test_guard_rejects_return_of_generic_tests(command):
    workflow = copy.deepcopy(_workflow())
    workflow['jobs']['smoke']['steps'].append({'run': command})
    with pytest.raises(AssertionError, match='общие тесты'):
        _assert_event_only_smoke(workflow)


def test_guard_rejects_event_test_disguised_as_full_suite():
    workflow = copy.deepcopy(_workflow())
    step = next(s for s in workflow['jobs']['smoke']['steps'] if 'PR_TITLE_CHECK' in s.get('env', {}))
    step['run'] += ' tests/'
    with pytest.raises(AssertionError):
        _assert_event_only_smoke(workflow)


def test_generic_tests_still_have_complete_quality_owners():
    """Нельзя убрать дубль из smoke и одновременно сузить основной набор."""
    for shard in range(1, 5):
        script = ROOT / f'.github/ci-groups/fast-{shard}.sh'
        commands = [shlex.split(line) for line in script.read_text().splitlines()
                    if line.startswith('python3 -m pytest')]
        assert commands == [['python3', '-m', 'pytest', '-o', 'faulthandler_timeout=60',
                             '-n', 'auto', '--dist', 'loadfile', 'tests/', '--ignore=tests/contracts', *['--ignore=' + f for f in PREFLIGHT_TESTS],
                             '-q', '-m', 'not slow',
                             '--ci-shard', f'{shard}/4',
                             '${AI_OPS_CI_SHARD_XML:+--junitxml=$AI_OPS_CI_SHARD_XML}']]
    script = (ROOT / '.github/ci-groups/contracts.sh').read_text()
    commands = [shlex.split(line) for line in script.splitlines() if line.startswith('python3 -m pytest')]
    assert commands == [['python3', '-m', 'pytest', '-n', 'auto', '--dist', 'loadfile',
                         'tests/contracts', 'tests/unit/test_validate_release_claims.py', '-q']]
    quality = yaml.safe_load((ROOT / '.github/workflows/package-quality.yml').read_text())
    owners = [step for step in quality['jobs']['lint']['steps']
              if all(path in step.get('run', '') for path in PREFLIGHT_TESTS)]
    assert len(owners) == 1 and 'if' not in owners[0] and not owners[0].get('continue-on-error')
    assert shlex.split(owners[0]['run']) == ['python3', '-m', 'pytest', *PREFLIGHT_TESTS, '-q']
    scripts = {entry['script'] for entry in quality['jobs']['quality']['strategy']['matrix']['include']}
    assert {f'.github/ci-groups/fast-{s}.sh' for s in range(1, 5)} <= scripts
    assert '.github/ci-groups/contracts.sh' in scripts


def test_expensive_pr_checks_wait_for_ready_and_start_on_ready_event():
    workflow = _workflow()
    on = workflow.get('on', workflow.get(True))  # PyYAML YAML 1.1: on — boolean
    assert {'opened', 'reopened', 'synchronize', 'ready_for_review'} <= set(on['pull_request']['types'])
    for name in ('smoke', 'windows-team-hook'):
        assert workflow['jobs'][name]['if'] == (
            "github.event_name != 'pull_request' || github.event.pull_request.draft == false")


def _assert_nightly_events(workflow):
    events = workflow.get('on', workflow.get(True))
    assert set(events) == {'schedule', 'workflow_dispatch'}, (
        'ночной набор запускается только по расписанию и вручную, не после merge')
    assert events['schedule'] and all(item.get('cron') for item in events['schedule'])


@pytest.mark.parametrize('name', ['nightly-coverage', 'nightly-quality'])
def test_nightly_workflows_do_not_run_after_each_merge(name):
    workflow = yaml.safe_load((ROOT / f'.github/workflows/{name}.yml').read_text())
    _assert_nightly_events(workflow)


@pytest.mark.parametrize('event', ['push', 'pull_request', 'workflow_run'])
def test_guard_rejects_automatic_post_merge_nightly_trigger(event):
    workflow = {'on': {'schedule': [{'cron': '17 3 * * *'}], 'workflow_dispatch': {}, event: {}}}
    with pytest.raises(AssertionError, match='не после merge'):
        _assert_nightly_events(workflow)
