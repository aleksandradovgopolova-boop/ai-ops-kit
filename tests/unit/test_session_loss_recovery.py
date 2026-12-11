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
    with pytest.raises(ValueError, match='qualification seal'):
        sessions.begin(case['new'], 'codex', SESSION, 'No unsealed replacement', 'too-early')
    calls = (case['new'] / '.ai/runtime/process-calls.jsonl').read_bytes()
    sealed = intake.qualify(case['new'], 'codex', SESSION, receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
    assert sealed['status'] == 'verified_qualification' and sealed['accepted'] is True and sealed['models'] == 0
    assert (case['new'] / '.ai/runtime/process-calls.jsonl').read_bytes() == calls
    assert store.document(receipt['receipt'])['accepted'] is False
    ordinary = sessions.begin(case['new'], 'codex', SESSION, 'Next actual task', 'next-turn')
    assert ordinary['request_id'] != task['request_id'] and not ordinary.get('loss_lineage')
    (case['new'] / 'next-source.txt').write_text('new source after historical qualification')
    sessions.git(case['new'], 'add', 'next-source.txt')
    sessions.git(case['new'], 'commit', '-qm', 'future ordinary source')
    sessions.git(case['new'], 'branch', 'future-ref')
    (case['new'] / 'next-source.txt').write_text('ordinary index/worktree edit')
    sessions.git(case['new'], 'add', 'next-source.txt')
    assert sessions.load(case['new'], 'codex', SESSION) == ordinary
    later = sessions.begin(case['new'], 'codex', SESSION, 'Another actual task', 'later-turn')
    assert later['request_id'] != ordinary['request_id']
    assert intake.qualify(case['new'], 'codex', SESSION, receipt['receipt'], receipt['receipt_sha256'],
                          quiescent_window=True, reconcile=True) == sealed
    assert protected(case) == case['before']


def test_forged_accepted_status_without_execution_never_releases_qualification(case):
    receipt = committed(case)
    task = new_intake(case, receipt)
    assert task['status'] == 'pending' and not task.get('execution')
    task['status'] = 'accepted'
    record = sessions.session_dir(case['new'], 'codex', SESSION) / (task['request_id'] + '.json')
    record.write_text(json.dumps(task))
    with pytest.raises(ValueError, match='нет подтверждения фактического успешного запуска'):
        sessions.verify(case['new'], 'codex', SESSION)
    before = record.read_bytes()
    with pytest.raises(ValueError):
        sessions.begin(case['new'], 'codex', SESSION, 'No unverified replacement', 'unverified-next')
    assert sessions.load(case['new'], 'codex', SESSION)['request_id'] == task['request_id']
    assert record.read_bytes() == before and protected(case) == case['before']


def accepted_fixture(case, mode='success'):
    from test_project_session import fixture_producer
    fixture_producer(case['new'], mode)
    receipt = committed(case)
    task = new_intake(case, receipt)
    executed = sessions.execute(case['new'], 'codex', SESSION, {'task_type': 'research'})
    assert (case['new'] / '.ai/runtime/process-observed').read_text() == task['prompt']
    return receipt, executed


def seal(case, receipt, *, reconcile=False, root=None, session=SESSION):
    return intake.qualify(root or case['new'], 'codex', session, receipt['receipt'], receipt['receipt_sha256'],
                          quiescent_window=True, reconcile=reconcile)


@pytest.mark.parametrize('failure', ['pending', 'status-only', 'failed', 'stale-file', 'stale-source', 'foreign-root', 'foreign-session', 'stripped-lineage'])
def test_qualify_never_seals_unverified_or_foreign_task(case, failure):
    if failure in ('pending', 'status-only'):
        receipt = committed(case)
        task = new_intake(case, receipt)
    else:
        receipt, task = accepted_fixture(case, 'error' if failure == 'failed' else 'success')
    record = sessions.session_dir(case['new'], 'codex', SESSION) / (task['request_id'] + '.json')
    if failure == 'status-only':
        task['status'] = 'accepted'
        record.write_text(json.dumps(task))
    elif failure == 'stale-file':
        (case['new'] / next(iter(task['execution']['files']))).write_text('changed after execution')
    elif failure == 'stale-source':
        (case['new'] / 'unverified-source').write_text('not canonically verified')
    elif failure == 'stripped-lineage':
        task.pop('loss_lineage')
        record.write_text(json.dumps(task))
    before = _state([record, record.parent / 'active.json'])
    with pytest.raises((ValueError, KeyError)):
        seal(case, receipt, root=case['root'] if failure == 'foreign-root' else None,
             session='other-session' if failure == 'foreign-session' else SESSION)
    assert _state([record, record.parent / 'active.json']) == before
    assert not store.has_qualification_evidence(Path(receipt['receipt']).parent)
    assert protected(case) == case['before']


@pytest.mark.parametrize('target', ['qualification-intent.json', 'qualification-receipt.json', 'qualification-commit.json'])
@pytest.mark.parametrize('phase', ['before-link', 'after-link'])
def test_real_sigkill_qualification_requires_same_known_reconcile(case, target, phase):
    receipt, task = accepted_fixture(case)
    calls = (case['new'] / '.ai/runtime/process-calls.jsonl').read_bytes()
    script = f"""
import os, signal
from pathlib import Path
from ai_ops_kit.lifecycle import session_loss_store as store, session_loss_intake as intake
original = store.io.os.link
def kill(source, destination, *args, **kwargs):
    if destination == {target!r}:
        if {phase!r} == 'after-link': original(source, destination, *args, **kwargs)
        os.kill(os.getpid(), signal.SIGKILL)
    return original(source, destination, *args, **kwargs)
store.io.os.link = kill
intake.qualify(Path({str(case['new'])!r}), 'codex', {SESSION!r}, {receipt['receipt']!r}, {receipt['receipt_sha256']!r}, quiescent_window=True)
"""
    result = subprocess.run([sys.executable, '-c', script], cwd=case['root'], capture_output=True,
                            env=dict(os.environ, PYTHONPATH=str(Path(sessions.__file__).resolve().parents[2])))
    assert result.returncode == -signal.SIGKILL, result.stderr.decode()
    directory = Path(receipt['receipt']).parent
    intent = store.known_intent(directory, 'qualification-intent.json')
    temporary = list(directory.glob('.creating-qualification-*'))
    assert len(temporary) == 1
    preserved = _state(temporary)
    with pytest.raises(ValueError, match='known qualification'):
        seal(case, receipt)
    if target != 'qualification-commit.json' or phase != 'after-link':
        with pytest.raises(ValueError, match='qualification seal'):
            sessions.load(case['new'], 'codex', SESSION)
        with pytest.raises(ValueError):
            sessions.begin(case['new'], 'codex', SESSION, 'No partial bypass', 'partial')
        with pytest.raises(ValueError):
            work_claims.team_view(case['new'], [case['row']], False)
    sealed = seal(case, receipt, reconcile=True)
    assert sealed['operation_id'] == intent['operation_id'] and sealed['request_id'] == task['request_id']
    assert _state(temporary) == preserved
    assert seal(case, receipt, reconcile=True) == sealed
    assert sessions.begin(case['new'], 'codex', SESSION, 'Following task', 'after-seal')['request_id'] != task['request_id']
    assert (case['new'] / '.ai/runtime/process-calls.jsonl').read_bytes() == calls
    assert protected(case) == case['before']


@pytest.mark.parametrize('change', ['task', 'evidence', 'missing-intent', 'missing-receipt', 'missing-commit', 'receipt-bytes', 'seal-mode', 'unknown-temporary'])
def test_historical_seal_tamper_blocks_without_rewriting_records(case, change):
    receipt, task = accepted_fixture(case)
    seal(case, receipt)
    ordinary = sessions.begin(case['new'], 'codex', SESSION, 'Following task', 'after-seal')
    directory = Path(receipt['receipt']).parent
    record = sessions.session_dir(case['new'], 'codex', SESSION) / (task['request_id'] + '.json')
    if change == 'task':
        task['execution']['exit_code'] = 7
        record.write_text(json.dumps(task))
    elif change == 'evidence':
        (case['new'] / next(iter(task['execution']['files']))).write_text('changed historical artifact')
    elif change.startswith('missing-'):
        (directory / ('qualification-' + change.removeprefix('missing-') + '.json')).unlink()
    elif change == 'receipt-bytes':
        (directory / 'qualification-receipt.json').write_text('{}\n')
    elif change == 'seal-mode':
        (directory / 'qualification-intent.json').chmod(0o644)
    else:
        (directory / '.creating-qualification-intent.json-not-a-uuid').write_text('{}')
    before = _state([path for path in directory.iterdir() if path.is_file()] + list(record.parent.glob('*.json')))
    with pytest.raises((ValueError, OSError)):
        sessions.load(case['new'], 'codex', SESSION)
    with pytest.raises((ValueError, OSError)):
        sessions.begin(case['new'], 'codex', SESSION, 'No tampered replacement', 'tampered')
    assert _state([Path(path) for path in before]) == before
    assert json.loads((record.parent / 'active.json').read_text())['request_id'] == ordinary['request_id']
    assert protected(case) == case['before']


@pytest.mark.parametrize('change', ['source', 'evidence', 'intent', 'temporary'])
def test_partial_seal_reconcile_rejects_stale_or_conflicting_inputs_before_writes(case, monkeypatch, change):
    receipt, task = accepted_fixture(case)
    original = store.create
    def interrupted(path, value):
        result = original(path, value)
        if path.name == 'qualification-intent.json':
            raise InterruptedError('stop after durable qualification intent')
        return result
    with monkeypatch.context() as patch:
        patch.setattr(store, 'create', interrupted)
        with pytest.raises(InterruptedError):
            seal(case, receipt)
    directory = Path(receipt['receipt']).parent
    intent = directory / 'qualification-intent.json'
    if change == 'source':
        (case['new'] / 'unverified-source').write_text('new source before seal commit')
    elif change == 'evidence':
        (case['new'] / next(iter(task['execution']['files']))).write_text('stale evidence')
    elif change == 'intent':
        value = store.document(intent)
        value['request_id'] = '0' * 32
        intent.write_bytes(store.io.encoded(value))
    else:
        (directory / ('.creating-qualification-receipt.json-' + 'a' * 32)).write_text('{}')
    before = _state([path for path in directory.iterdir() if path.is_file()])
    with pytest.raises((ValueError, OSError)):
        seal(case, receipt, reconcile=True)
    assert _state([Path(path) for path in before]) == before
    assert not (directory / 'qualification-receipt.json').exists()
    assert not (directory / 'qualification-commit.json').exists()
    assert protected(case) == case['before']


def test_qualification_cli_distinguishes_new_acceptance_and_never_reruns_process(case, capsys):
    from ai_ops_kit.cli import project_session as cli
    receipt, task = accepted_fixture(case)
    calls = (case['new'] / '.ai/runtime/process-calls.jsonl').read_bytes()
    args = ['--project', str(case['new']), '--runtime', 'codex', '--session', SESSION,
            '--after-loss', receipt['receipt'], '--receipt-sha256', receipt['receipt_sha256'], '--quiescent-window']
    assert cli.main(['loss', 'qualify', *args]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'verified_qualification' and result['accepted'] is True and result['models'] == 0
    assert result['request_id'] == task['request_id']
    assert store.document(receipt['receipt'])['accepted'] is False
    assert cli.main(['loss', 'qualify', *args]) == 2
    assert json.loads(capsys.readouterr().out)['accepted'] is False
    assert cli.main(['loss', 'qualify-reconcile', *args]) == 0
    assert json.loads(capsys.readouterr().out) == result
    assert (case['new'] / '.ai/runtime/process-calls.jsonl').read_bytes() == calls
    assert protected(case) == case['before']


def test_qualification_cannot_reconcile_unknown_intent_or_skip_window(case):
    receipt, _ = accepted_fixture(case)
    with pytest.raises(ValueError, match='known durable intent'):
        seal(case, receipt, reconcile=True)
    with pytest.raises(ValueError, match='quiescent-window'):
        intake.qualify(case['new'], 'codex', SESSION, receipt['receipt'], receipt['receipt_sha256'])
    assert not store.has_qualification_evidence(Path(receipt['receipt']).parent)
    assert protected(case) == case['before']
