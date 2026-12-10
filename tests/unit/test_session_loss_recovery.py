"""Независимо найденные seams: потерянный journal и SIGKILL task/pointer create."""
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys

import pytest

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_loss_intake as intake
from ai_ops_kit.lifecycle import session_loss_store as store
from ai_ops_kit.lifecycle import work_claims
from test_session_loss import case as _case_fixture, committed, new_intake, protected, SESSION

pytestmark = pytest.mark.skipif(os.name != 'posix', reason='POSIX administrative orphan recovery')


@pytest.fixture
def case(tmp_path, monkeypatch):
    return _case_fixture.__wrapped__(tmp_path, monkeypatch)


@pytest.mark.parametrize('action', ['load', 'ordinary-intake', 'explicit-intake', 'reconcile', 'view'])
def test_lone_commit_cannot_disguise_allocated_task_as_ordinary(case, action):
    receipt = committed(case)
    task = new_intake(case, receipt)
    directory = Path(receipt['receipt']).parent
    (directory / 'intake-intent.json').unlink()
    task.pop('loss_lineage')
    path = sessions.session_dir(case['new'], 'codex', SESSION) / (task['request_id'] + '.json')
    path.write_text(json.dumps(task))
    assert (directory / 'intake-commit.json').exists()
    before = path.read_bytes()
    with pytest.raises((ValueError, OSError)):
        if action == 'load':
            sessions.load(case['new'], 'codex', SESSION)
        elif action == 'ordinary-intake':
            from ai_ops_kit.cli import project_session as cli
            cli.initial_intake(case['new'], 'codex', SESSION, 'Do not allocate again')
        elif action == 'explicit-intake':
            new_intake(case, receipt)
        elif action == 'reconcile':
            intake.reconcile(case['new'], receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
        else:
            work_claims.team_view(case['new'], [case['row']], False)
    assert not (directory / 'intake-intent.json').exists()  # no fabricated repair
    assert path.read_bytes() == before
    assert protected(case) == case['before']


def interrupted_intake(case, receipt, target, phase):
    script = f"""
import os, signal
from pathlib import Path
from ai_ops_kit.lifecycle import session_loss_store as store, session_loss_intake as intake
original = store.io.os.link
def kill(source, destination, *args, **kwargs):
    selected = destination == 'active.json' if {target!r} == 'pointer' else (destination.endswith('.json') and len(destination) == 37)
    if selected:
        if {phase!r} == 'after-link':
            original(source, destination, *args, **kwargs)
        os.kill(os.getpid(), signal.SIGKILL)
    return original(source, destination, *args, **kwargs)
store.io.os.link = kill
intake.intake(Path({str(case['new'])!r}), 'codex', {SESSION!r}, 'New qualification', {receipt['receipt']!r}, {receipt['receipt_sha256']!r}, quiescent_window=True)
"""
    result = subprocess.run([sys.executable, '-c', script], cwd=case['root'], capture_output=True,
                            env=dict(os.environ, PYTHONPATH=str(Path(sessions.__file__).resolve().parents[2])))
    assert result.returncode == -signal.SIGKILL, result.stderr.decode()
    intent = store.known_intent(Path(receipt['receipt']).parent, 'intake-intent.json')
    directory = sessions.session_dir(case['new'], 'codex', SESSION)
    leftovers = list(directory.glob('.creating-*'))
    assert len(leftovers) == 1
    return intent, leftovers[0]


@pytest.mark.parametrize('phase', ['before-link', 'after-link'])
@pytest.mark.parametrize('target', ['task', 'pointer'])
def test_sigkill_task_or_pointer_create_reconciles_exact_allocated_payload(case, phase, target):
    receipt = committed(case)
    intent, temporary = interrupted_intake(case, receipt, target, phase)
    expected = temporary.read_bytes()
    task = intake.reconcile(case['new'], receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
    assert task['request_id'] == intent['task']['request_id']
    assert sessions.load(case['new'], 'codex', SESSION) == task
    assert temporary.read_bytes() == expected  # no cleanup or evidence deletion
    assert protected(case) == case['before']


def _state(paths):
    result = {}
    for path in paths:
        info = path.lstat()
        data = os.readlink(path) if stat.S_ISLNK(info.st_mode) else path.read_bytes()
        result[str(path)] = (info.st_mode, info.st_ino, info.st_nlink, data)
    return result


@pytest.mark.parametrize('target', ['task', 'pointer'])
@pytest.mark.parametrize('poison', ['bytes', 'mode', 'suffix', 'symlink', 'foreign-hardlink', 'unrelated'])
def test_reconcile_preserves_and_blocks_conflicting_temporaries(case, target, poison):
    receipt = committed(case)
    intent, temporary = interrupted_intake(case, receipt, target, 'before-link')
    directory = temporary.parent
    external = case['new'].parent / 'external-negative-proof'
    if poison == 'bytes':
        temporary.write_bytes(temporary.read_bytes().replace(b'request_id', b'foreign_id'))
    elif poison == 'mode':
        temporary.chmod(0o644)
    elif poison == 'suffix':
        renamed = temporary.with_name(temporary.name[:-32] + 'not-a-uuid')
        temporary.rename(renamed)
        temporary = renamed
    elif poison == 'symlink':
        external.write_bytes(temporary.read_bytes())
        temporary.unlink()
        temporary.symlink_to(external)
    elif poison == 'foreign-hardlink':
        os.link(temporary, external)
    else:
        (directory / 'foreign-state.json').write_text('unrelated writer')
    paths = list(directory.iterdir()) + ([external] if external.exists() else [])
    before = _state(paths)
    with pytest.raises((ValueError, OSError)):
        intake.reconcile(case['new'], receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
    assert _state(paths) == before
    assert not (Path(receipt['receipt']).parent / 'intake-commit.json').exists()
    assert protected(case) == case['before']
    assert intent['task']['request_id'] != case['request']


@pytest.mark.parametrize('target', ['task', 'pointer'])
def test_after_link_extra_hardlink_is_not_atomic_create_pair(case, target):
    receipt = committed(case)
    _, temporary = interrupted_intake(case, receipt, target, 'after-link')
    external = case['new'].parent / 'third-hardlink'
    os.link(temporary, external)
    assert temporary.stat().st_nlink == 3
    before = _state(list(temporary.parent.iterdir()) + [external])
    with pytest.raises(ValueError, match='unsafe/conflicting'):
        intake.reconcile(case['new'], receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
    assert _state(list(temporary.parent.iterdir()) + [external]) == before
    assert protected(case) == case['before']


def test_deleted_allocation_pair_and_lineage_cannot_disguise_task_as_ordinary(case):
    receipt = committed(case)
    task = new_intake(case, receipt)
    directory = Path(receipt['receipt']).parent
    for name in ('intake-intent.json', 'intake-commit.json'):
        (directory / name).unlink()
    task.pop('loss_lineage')
    record = sessions.session_dir(case['new'], 'codex', SESSION) / (task['request_id'] + '.json')
    record.write_text(json.dumps(task))
    assert all((directory / name).is_file() for name in ('intent.json', 'receipt.json', 'commit.json'))
    before = record.read_bytes()
    with pytest.raises(ValueError, match='allocation.*unknown'):
        sessions.load(case['new'], 'codex', SESSION)
    assert record.read_bytes() == before and protected(case) == case['before']
    assert not (directory / 'intake-intent.json').exists()
    assert not (directory / 'intake-commit.json').exists()


def test_legitimate_ordinary_task_after_verified_fixture_qualification_keeps_working(case):
    # A real observed fixture process produces the accepted record; no live model or human acceptance.
    from test_project_session import fixture_producer
    fixture_producer(case['new'])
    receipt = committed(case)
    task = new_intake(case, receipt)
    completed = sessions.execute(case['new'], 'codex', SESSION, {'task_type': 'research'})
    assert completed['request_id'] == task['request_id'] and completed['status'] == 'accepted'
    assert sessions.verify(case['new'], 'codex', SESSION)['accepted'] is True
    ordinary = sessions.begin(case['new'], 'codex', SESSION, 'Next actual task', 'next-turn')
    assert ordinary['request_id'] != task['request_id'] and not ordinary.get('loss_lineage')
    assert sessions.load(case['new'], 'codex', SESSION) == ordinary
    assert protected(case) == case['before']
