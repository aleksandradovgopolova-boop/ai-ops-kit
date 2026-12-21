"""Настоящий CI-dispatcher исполняет подходящий набор и сохраняет ошибки команд."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest
import yaml

from ai_ops_kit.devtools import release_plan

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path('.github/ci-groups/pipeline-e2e.sh')
CONTRACTS = ['-m', 'pytest', 'tests/contracts/', '-v', '--tb=short']
UNIT = ['-m', 'pytest', 'tests/unit/test_installer_bootstrap.py', '-q', '--tb=short']
PROBE = ['-m', 'pytest', 'tests/integration/bootstrap_probe.py', '-q', '-s', '--tb=short']


def _run(tmp_path, *, event='pull_request', draft='false', matrix='3.12', actual='3.12',
         primary='3.12', failure='', version_failure=False):
    if os.name == 'nt':
        pytest.skip('dispatcher исполняется в Ubuntu CI; POSIX subprocess проверяется на Linux/macOS')
    script = tmp_path / SCRIPT
    script.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / SCRIPT, script)
    (tmp_path / '.python-version').write_text(primary + '\n')
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    fake = bindir / 'python3'
    # Это настоящий подпроцесс dispatcher. Только pytest/toolchain заменены свидетелем;
    # fixture не исполняет код Kit и не запускает сеть/модели/установку.
    fake.write_text(f'#!{sys.executable}\n' + '''import json, os, sys
from pathlib import Path
if sys.argv[1] == '-c':
    if os.environ['VERSION_FAILURE'] == '1':
        raise SystemExit(23)
    print(os.environ['ACTUAL_PYTHON'])
else:
    with Path(os.environ['COMMAND_LOG']).open('a') as stream:
        stream.write(json.dumps(sys.argv[1:]) + '\\n')
    if os.environ['FAIL_PATH'] and os.environ['FAIL_PATH'] in sys.argv:
        raise SystemExit(17)
''')
    fake.chmod(0o755)
    log = tmp_path / 'commands.jsonl'
    env = {k: v for k, v in os.environ.items()
           if k not in ('GITHUB_EVENT_NAME', 'AI_OPS_PR_DRAFT', 'AI_OPS_PIPELINE_PYTHON')}
    env.update(PATH=str(bindir) + os.pathsep + env['PATH'],
               ACTUAL_PYTHON=actual, COMMAND_LOG=str(log), FAIL_PATH=failure,
               VERSION_FAILURE='1' if version_failure else '0')
    for key, value in (('GITHUB_EVENT_NAME', event), ('AI_OPS_PR_DRAFT', draft),
                       ('AI_OPS_PIPELINE_PYTHON', matrix)):
        if value is not None:
            env[key] = value
    result = subprocess.run(['bash', str(script)], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=20)
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return result, calls


def test_ready_primary_pr_runs_only_real_bootstrap_probe(tmp_path):
    result, calls = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert calls == [PROBE]  # side-effect proof: отдельная проба действительно вызвана


@pytest.mark.parametrize('kwargs', [
    {'draft': 'true'}, {'draft': None}, {'draft': 'null'}, {'draft': 'unknown'},
    {'event': None}, {'event': 'workflow_dispatch'}, {'event': 'workflow_call'},
    {'event': 'push'}, {'event': 'unknown'}, {'matrix': None}, {'matrix': '3.13'},
    {'matrix': '3.13', 'actual': '3.13'}, {'actual': '3.13'},
    {'actual': 'unknown'}, {'primary': ''}, {'primary': 'invalid'},
])
def test_other_or_unknown_context_keeps_all_compatibility_checks(tmp_path, kwargs):
    result, calls = _run(tmp_path, **kwargs)
    assert result.returncode == 0, result.stderr
    assert calls == [CONTRACTS, UNIT, PROBE]


def test_default_python_change_tracks_the_real_primary_owner(tmp_path):
    result, calls = _run(tmp_path, primary='3.13', matrix='3.13', actual='3.13')
    assert result.returncode == 0, result.stderr
    assert calls == [PROBE]


@pytest.mark.parametrize(('path', 'expected'), [
    ('tests/contracts/', [CONTRACTS]),
    ('tests/unit/test_installer_bootstrap.py', [CONTRACTS, UNIT]),
    ('tests/integration/bootstrap_probe.py', [CONTRACTS, UNIT, PROBE]),
])
def test_failed_command_cannot_be_hidden_by_a_later_success(tmp_path, path, expected):
    result, calls = _run(tmp_path, draft='true', failure=path)
    assert result.returncode == 17
    assert calls == expected


def test_ready_primary_probe_failure_is_still_failure(tmp_path):
    result, calls = _run(tmp_path, failure='tests/integration/bootstrap_probe.py')
    assert result.returncode == 17
    assert calls == [PROBE]


def test_unavailable_actual_python_stops_before_a_false_success(tmp_path):
    result, calls = _run(tmp_path, version_failure=True)
    assert result.returncode == 23
    assert calls == []


def _workflow():
    return yaml.safe_load((ROOT / '.github/workflows/package-quality.yml').read_text())


def test_workflow_wires_real_event_and_matrix_to_the_tested_dispatcher():
    jobs = _workflow()['jobs']
    pipeline = jobs['pipeline-e2e']
    assert pipeline['strategy']['matrix']['python-version'] == ['3.12', '3.13']
    steps = [s for s in pipeline['steps'] if 'pipeline-e2e.sh' in s.get('run', '')]
    assert len(steps) == 1
    assert shlex.split(steps[0]['run']) == ['bash', SCRIPT.as_posix()]
    assert steps[0]['env'] == {
        'AI_OPS_PR_DRAFT': '${{ toJSON(github.event.pull_request.draft) }}',
        'AI_OPS_PIPELINE_PYTHON': '${{ matrix.python-version }}',
    }
    # Dispatcher может сузить набор лишь там, где quality действительно имеет хозяина.
    assert jobs['quality']['if'] == (
        "github.event_name != 'pull_request' || github.event.pull_request.draft == false")
    assert pipeline.get('if') is None
    assert not any('-m pytest' in s.get('run', '') for s in pipeline['steps'])


@pytest.mark.parametrize('changed', ['.python-version', SCRIPT.as_posix()])
def test_release_fingerprint_observes_real_dispatch_inputs_without_writing_source(tmp_path, changed):
    expected = {'.python-version', SCRIPT.as_posix()}
    original = {name: (ROOT / name).read_bytes() for name in expected}
    for name in set(release_plan._INPUTS) | expected:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    (tmp_path / 'newsfragments').mkdir()
    before = release_plan.input_digests(tmp_path)
    assert expected <= before.keys(), 'dispatch и его основной Python обязаны участвовать в binding'
    target = tmp_path / changed
    target.write_bytes(target.read_bytes() + b'\n')
    after = release_plan.input_digests(tmp_path)
    assert after[changed] != before[changed]
    assert {k: v for k, v in before.items() if k != changed} == {
        k: v for k, v in after.items() if k != changed}
    assert {name: (ROOT / name).read_bytes() for name in expected} == original
