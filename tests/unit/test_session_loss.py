"""Real Git loss fixtures; neither ApprovalRecord nor live model acceptance."""
import copy
import json
import os
import socket
import shutil
import sys
import subprocess
from pathlib import Path

import pytest
import yaml

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_loss as loss
from ai_ops_kit.lifecycle import session_loss_store as store
from ai_ops_kit.lifecycle import session_loss_intake as intake
from ai_ops_kit.lifecycle import work_claims, active_work
from test_project_session import project as _project_fixture

pytestmark = pytest.mark.skipif(os.name != 'posix', reason='POSIX administrative orphan recovery')
SESSION = 'lost-fixture-session'


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = _project_fixture.__wrapped__(tmp_path, monkeypatch)
    (root / '.gitignore').write_text('.ai/runtime/\n')
    sessions.git(root, 'add', '.gitignore')
    sessions.git(root, 'commit', '-qm', 'ignore private fixture records')
    old, new = tmp_path / 'lost', tmp_path / 'new'
    sessions.git(root, 'worktree', 'add', '-qb', 'old-fixture', str(old))
    sessions.git(root, 'worktree', 'add', '-qb', 'new-fixture', str(new))
    task = sessions.begin(old, 'codex', SESSION, 'Original task')
    directory = sessions.session_dir(old, 'codex', SESSION)
    (directory / (task['request_id'] + '.execution-claim')).write_bytes(b'original unknown result')
    (directory / 'active.json').unlink()
    (directory / (task['request_id'] + '.json')).unlink()
    admin = Path(sessions.git(old, 'rev-parse', '--absolute-git-dir'))
    (old / '.git').unlink()
    dead_process = subprocess.Popen(['true'])
    dead_process.wait()
    row = {'id': 'session-' + task['request_id'], 'branch': 'old-fixture', 'machine': socket.gethostname(),
           'owner_session': SESSION, 'owner_pid': dead_process.pid, 'worktree': str(old),
           'status': 'in-progress', 'affected_areas': ['src'], 'started_at': '2026-01-01T00:00:00Z'}
    common = store.common(root)
    registry = common / 'ai-ops/active-work.yaml'
    registry.parent.mkdir(exist_ok=True)
    registry.write_text(yaml.safe_dump({'schema_version': 1, 'kind': 'active-work', 'active': [row]}))
    claim = work_claims.claim_to_copies(root, row)
    assert claim.is_file()
    result = {'root': root, 'old': old, 'new': new, 'request': task['request_id'], 'row': row,
              'registry': registry, 'claim': claim, 'admin': admin, 'directory': directory}
    result['before'] = protected(result)
    return result


def protected(case):
    return {str(path): (path.read_bytes(), path.stat().st_mode) if path.exists() else None for path in
            (case['registry'], case['claim'], case['admin'] / 'index', case['admin'] / 'HEAD',
             case['old'] / '.ai-ops.yaml', case['directory'] / (case['request'] + '.execution-claim'))}


def captured(case):
    return loss.capture(case['root'], case['old'], 'codex', SESSION, case['request'], quiescent_window=True)


def committed(case):
    return loss.apply(case['root'], captured(case), quiescent_window=True)


def new_intake(case, receipt):
    return intake.intake(case['new'], 'codex', SESSION, 'New explicit qualification', receipt['receipt'],
                         receipt['receipt_sha256'], quiescent_window=True)


def test_loss_disposition_preserves_real_orphan_bytes_and_new_task_is_not_accepted(case):
    value = captured(case)
    assert value['frozen']['identity']['candidate'] == sessions.git(case['root'], 'rev-parse', 'old-fixture')
    assert not (case['old'] / '.git').exists()
    receipt = loss.apply(case['root'], value, quiescent_window=True)
    assert receipt['status'] == 'lost_not_accepted' and receipt['accepted'] is False and receipt['models'] == 0
    assert protected(case) == case['before']
    view = work_claims.team_view(case['root'], [case['row']], False)
    assert view[0]['status'] == 'superseded' and view[0]['status_reason'] == 'lost_not_accepted'
    assert active_work.persist_reconciliation(case['registry'], view) == 0
    assert protected(case) == case['before']
    task = new_intake(case, receipt)
    assert task['request_id'] != case['request'] and task['status'] == 'pending'
    assert task['loss_lineage']['old_candidate'] == value['frozen']['identity']['candidate']
    assert sessions.load(case['new'], 'codex', SESSION) == task
    assert not task.get('verification') and not task.get('execution')
    assert protected(case) == case['before']
    with pytest.raises(ValueError, match='known new intake'):
        new_intake(case, receipt)
    assert intake.reconcile(case['new'], receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True) == task


def test_missing_old_state_without_explicit_loss_never_becomes_new_task(case):
    with pytest.raises(ValueError, match='active.json'):
        sessions.load(case['old'], 'codex', SESSION, missing_ok=True)
    assert not list((store.common(case['root']) / store.AREA).glob('*'))
    assert protected(case) == case['before']


def test_capture_refuses_missing_retained_index_without_writes(case):
    index = case['admin'] / 'index'
    assert index.is_file() and store.fingerprint(index) is not None
    index.unlink()  # Demonstrate actual loss before testing eligibility.
    common = store.common(case['root'])
    before = store.inventory(common, ['ai-ops', 'worktrees'])
    old_before = store.inventory(case['old'], ['.'])
    protected_before = protected(case)
    with pytest.raises(ValueError, match='retained old index'):
        captured(case)
    assert not index.exists()
    assert store.inventory(common, ['ai-ops', 'worktrees']) == before
    assert store.inventory(case['old'], ['.']) == old_before
    assert protected(case) == protected_before
    assert not (common / store.AREA).exists()


@pytest.mark.parametrize('field,value', [('owner_session', 'foreign'), ('machine', 'foreign'),
                                        ('owner_pid', None), ('owner_pid', 'live-self'), ('worktree', '/foreign')])
def test_capture_refuses_foreign_live_or_unknown_owner(case, field, value):
    document = yaml.safe_load(case['registry'].read_text())
    document['active'][0][field] = os.getpid() if value == 'live-self' else value
    case['registry'].write_text(yaml.safe_dump(document))
    with pytest.raises(ValueError):
        captured(case)
    assert not (store.common(case['root']) / store.AREA).exists()


@pytest.mark.parametrize('part', ['source', 'managed', 'config', 'claim', 'registry', 'index', 'refs', 'runtime'])
def test_full_cas_refuses_changed_fingerprint_before_any_disposition_write(case, part):
    value = captured(case)
    paths = {'source': case['old'] / 'AGENTS.md', 'managed': case['old'] / '.ai/managed/VERSION',
             'config': case['old'] / '.ai-ops.yaml', 'claim': case['claim'], 'registry': case['registry'],
             'index': case['admin'] / 'index', 'runtime': case['directory'] / 'new-evidence'}
    if part == 'refs':
        sessions.git(case['root'], 'branch', 'concurrent-new-ref')
    else:
        path = paths[part]
        path.write_bytes((path.read_bytes() if path.exists() else b'') + b'\nchanged')
    with pytest.raises((ValueError, OSError, yaml.YAMLError)):
        loss.apply(case['root'], value, quiescent_window=True)
    assert not (store.common(case['root']) / store.AREA).exists()


@pytest.mark.parametrize('lock', ['registry', 'requests', 'preparation'])
def test_held_cooperative_lock_refuses_capture(case, lock):
    path = {'registry': case['registry'], 'requests': case['directory'] / 'requests',
            'preparation': case['directory'] / 'preparation'}[lock]
    with sessions.session_lock(path):
        with pytest.raises(ValueError, match='busy'):
            captured(case)


@pytest.mark.parametrize('after_write', [1, 2, 3])
def test_disposition_crash_requires_known_reconcile_and_commit_last(case, monkeypatch, after_write):
    value = captured(case)
    original, count = store.create, [0]
    def crash(path, payload):
        result = original(path, payload)
        count[0] += 1
        if count[0] == after_write:
            raise InterruptedError('injected power loss after durable write')
        return result
    with monkeypatch.context() as patch:
        patch.setattr(store, 'create', crash)
        with pytest.raises(InterruptedError):
            loss.apply(case['root'], value, quiescent_window=True)
    directory = loss.operation(case['root'], case['request'])
    assert (directory / 'intent.json').is_file()
    with pytest.raises(ValueError, match='known loss operation'):
        loss.apply(case['root'], value, quiescent_window=True)
    if after_write < 3:
        with pytest.raises((ValueError, OSError)):
            work_claims.team_view(case['root'], [case['row']], False)
    receipt = loss.reconcile(case['root'], case['request'], quiescent_window=True)
    assert receipt['status'] == 'lost_not_accepted' and protected(case) == case['before']


@pytest.mark.parametrize('after_write', [1, 2, 3, 4])
def test_new_intake_crash_reconciles_allocated_id_without_duplicate(case, monkeypatch, after_write):
    receipt = committed(case)
    original, count = store.create, [0]
    def crash(path, payload):
        result = original(path, payload)
        count[0] += 1
        if count[0] == after_write:
            raise InterruptedError('injected intake power loss')
        return result
    with monkeypatch.context() as patch:
        patch.setattr(store, 'create', crash)
        with pytest.raises(InterruptedError):
            new_intake(case, receipt)
    intent = store.document(Path(receipt['receipt']).parent / 'intake-intent.json')
    request = intent['task']['request_id']
    with pytest.raises(ValueError):
        new_intake(case, receipt)
    if after_write < 4:
        with pytest.raises(ValueError, match='incomplete loss intake'):
            sessions.load(case['new'], 'codex', SESSION, missing_ok=True)
    task = intake.reconcile(case['new'], receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
    assert task['request_id'] == request
    directory = sessions.session_dir(case['new'], 'codex', SESSION)
    assert sorted(path.name for path in directory.glob('*.json')) == sorted([request + '.json', 'active.json'])
    assert sessions.load(case['new'], 'codex', SESSION) == task
    assert protected(case) == case['before']


@pytest.mark.parametrize('target', ['receipt', 'claim', 'old-task', 'old-source'])
def test_committed_receipt_rejects_tamper_and_old_record_reappearance(case, target):
    receipt = committed(case)
    if target == 'receipt':
        path = Path(receipt['receipt'])
        value = json.loads(path.read_text())
        value['accepted'] = True
        path.write_text(json.dumps(value))
    elif target == 'claim':
        case['claim'].write_text(case['claim'].read_text() + '# altered\n')
    elif target == 'old-task':
        (case['directory'] / (case['request'] + '.json')).write_text('{}')
    else:
        (case['old'] / 'AGENTS.md').write_text('modified')
    with pytest.raises((ValueError, OSError)):
        new_intake(case, receipt)


def test_new_refs_new_registry_rows_and_new_root_index_are_not_frozen_forever(case):
    receipt = committed(case)
    task = new_intake(case, receipt)
    sessions.git(case['new'], 'branch', 'legitimate-later-branch')
    (case['new'] / 'new-source').write_text('new work')
    sessions.git(case['new'], 'add', 'new-source')
    value = yaml.safe_load(case['registry'].read_text())
    value['active'].append(dict(case['row'], id='new-task', branch='new-fixture', worktree=str(case['new'])))
    case['registry'].write_text(yaml.safe_dump(value))
    assert sessions.load(case['new'], 'codex', SESSION) == task
    assert work_claims.team_view(case['new'], value['active'], False)[0]['status'] == 'superseded'


@pytest.mark.parametrize('name', ['loss_lineage', 'binding', 'input_origin'])
def test_new_task_cannot_drop_or_change_verified_intake_fields(case, name):
    receipt = committed(case)
    task = new_intake(case, receipt)
    path = sessions.session_dir(case['new'], 'codex', SESSION) / (task['request_id'] + '.json')
    changed = copy.deepcopy(task)
    changed.pop(name)
    path.write_text(json.dumps(changed))
    with pytest.raises((ValueError, KeyError)):
        sessions.load(case['new'], 'codex', SESSION)


@pytest.mark.parametrize('kind', ['symlink', 'hardlink', 'oversized', 'corrupt'])
def test_external_capture_and_receipt_artifacts_are_bounded_without_links(case, tmp_path, kind):
    value = captured(case)
    path = tmp_path / 'capture.json'
    checksum = store.create(path, value)
    if kind == 'symlink':
        target = tmp_path / 'linked.json'
        target.symlink_to(path)
        path = target
    elif kind == 'hardlink':
        os.link(path, tmp_path / 'hardlink.json')
    elif kind == 'oversized':
        with path.open('r+b') as handle:
            handle.truncate(store.io.LIMIT + 1)
    else:
        path.write_text('{')
    with pytest.raises((OSError, ValueError)):
        store.document(path, checksum)


def test_new_intake_requires_new_checkout_same_common_and_explicit_window(case, tmp_path):
    receipt = committed(case)
    with pytest.raises(ValueError, match='quiescent'):
        intake.intake(case['new'], 'codex', SESSION, 'new', receipt['receipt'], receipt['receipt_sha256'])
    foreign = tmp_path / 'foreign-repository'
    foreign.mkdir()
    subprocess.run(['git', '-C', str(foreign), 'init', '-q'], check=True)
    with pytest.raises(ValueError):
        intake.intake(foreign, 'codex', SESSION, 'new', receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
    with pytest.raises(ValueError):
        intake.intake(case['new'], 'codex', 'foreign-session', 'new', receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)


def test_source_changed_during_partial_intake_cannot_be_committed(case, monkeypatch):
    receipt = committed(case)
    original = store.create
    def crash(path, value):
        result = original(path, value)
        if path.name == 'intake-intent.json':
            raise InterruptedError('crash after allocated intent')
        return result
    with monkeypatch.context() as patch:
        patch.setattr(store, 'create', crash)
        with pytest.raises(InterruptedError):
            new_intake(case, receipt)
    (case['new'] / 'AGENTS.md').write_text((case['new'] / 'AGENTS.md').read_text() + '\n# changed new source\n')
    with pytest.raises(ValueError, match='source/config changed'):
        intake.reconcile(case['new'], receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
    assert not (Path(receipt['receipt']).parent / 'intake-commit.json').exists()


def test_canonical_run_preparation_and_registration_use_fresh_task_without_models(case, monkeypatch):
    from ai_ops_kit.cli import project_session as cli
    receipt = committed(case)
    task = new_intake(case, receipt)
    monkeypatch.chdir(case['new'])
    # Fixture controller prepares the ordinary workflow; no provider/model is executed.
    result = cli.main(['run', '--runtime', 'codex', '--session', SESSION,
                       '--signals', '{"task_type":"quick","size":"small","risk":"low"}'])
    assert result == 1  # prepared/blocked fixture outcome, never workflow acceptance
    prepared = sessions.load(case['new'], 'codex', SESSION)
    assert prepared['request_id'] == task['request_id'] and prepared['status'] != 'accepted'
    assert prepared.get('execution') or prepared.get('preparation')
    feature = case['new'] / 'features' / ('session-' + task['request_id'])
    assert (feature / 'run-plan.yaml').is_file() and (feature / 'workitem.yaml').is_file()
    assert prepared['execution']['prepared'] is True
    rows = yaml.safe_load(case['registry'].read_text())['active']
    assert next(row for row in rows if row['id'] == case['row']['id']) == case['row']
    assert case['claim'].read_bytes() == case['before'][str(case['claim'])][0]


def test_public_stock_dispatch_performs_capture_and_apply(case, tmp_path, capsys):
    from ai_ops_kit.cli import project_session as cli
    snapshot = tmp_path / 'external-capture.json'
    assert cli.main(['loss', 'capture', '--project', str(case['root']), '--old-root', str(case['old']),
                     '--runtime', 'codex', '--session', SESSION, '--request', case['request'],
                     '--snapshot', str(snapshot), '--quiescent-window']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['snapshot_sha256'] == store.io.sha(snapshot.read_bytes())
    assert cli.main(['loss', 'apply', '--project', str(case['root']), '--snapshot', str(snapshot),
                     '--snapshot-sha256', result['snapshot_sha256'], '--quiescent-window']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'lost_not_accepted' and result['accepted'] is False


@pytest.mark.parametrize('stage', [1, 2, 3])
def test_stop_before_disposition_write_never_changes_raw_state(case, monkeypatch, stage):
    value = captured(case)
    original, count = store.create, [0]
    def crash(path, payload):
        count[0] += 1
        if count[0] == stage:
            raise InterruptedError('injected before durable write')
        return original(path, payload)
    with monkeypatch.context() as patch:
        patch.setattr(store, 'create', crash)
        with pytest.raises(InterruptedError):
            loss.apply(case['root'], value, quiescent_window=True)
    assert protected(case) == case['before']
    if stage > 1:
        result = loss.reconcile(case['root'], case['request'], quiescent_window=True)
        assert result['accepted'] is False
    else:
        assert not loss.operation(case['root'], case['request']).exists()


@pytest.mark.parametrize('stage', [1, 2, 3, 4])
def test_stop_before_intake_write_never_allocates_a_second_persisted_id(case, monkeypatch, stage):
    receipt = committed(case)
    original, count = store.create, [0]
    def crash(path, payload):
        count[0] += 1
        if count[0] == stage:
            raise InterruptedError('injected before intake durable write')
        return original(path, payload)
    with monkeypatch.context() as patch:
        patch.setattr(store, 'create', crash)
        with pytest.raises(InterruptedError):
            new_intake(case, receipt)
    if stage == 1:
        assert not (Path(receipt['receipt']).parent / 'intake-intent.json').exists()
        task = new_intake(case, receipt)
    else:
        intent = store.document(Path(receipt['receipt']).parent / 'intake-intent.json')
        task = intake.reconcile(case['new'], receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
        assert task['request_id'] == intent['task']['request_id']
    assert sessions.load(case['new'], 'codex', SESSION) == task


def test_pid_reuse_after_committed_loss_does_not_reopen_disposed_task(case, monkeypatch):
    receipt = committed(case)
    monkeypatch.setattr(store.os, 'kill', lambda *_: None)
    assert new_intake(case, receipt)['status'] == 'pending'


def test_nearly_empty_old_worktree_keeps_unknown_old_installation_and_allows_new_qualification(case):
    for name in ('.ai/managed', '.codex', '.claude'):
        shutil.rmtree(case['old'] / name)
    for name in ('AGENTS.md', 'CLAUDE.md', '.ai-ops.yaml', 'ai-ops'):
        (case['old'] / name).unlink()
    (case['old'] / 'surviving-source').write_text('known surviving bytes')
    (case['directory'] / 'preserved-old-artifact').write_text('unknown old execution, never accepted')
    case['before'] = protected(case)
    value = captured(case)
    assert value['frozen']['owner']['.ai-ops.yaml'] is None
    assert value['frozen']['source']['AGENTS.md'] is None
    assert value['frozen']['target']['owner']['.ai-ops.yaml']['sha256']
    receipt = loss.apply(case['root'], value, quiescent_window=True)
    task = new_intake(case, receipt)
    assert task['status'] == 'pending' and task['binding']['root'] == str(case['new'])
    assert not (case['old'] / '.git').exists() and not (case['old'] / 'AGENTS.md').exists()
    assert protected(case) == case['before']


@pytest.mark.parametrize('part', ['source', 'managed', 'config', 'index'])
def test_new_target_full_fingerprint_is_cas_bound_until_disposition(case, part):
    value = captured(case)
    paths = {'source': case['root'] / 'AGENTS.md', 'managed': case['root'] / '.ai/managed/VERSION',
             'config': case['root'] / '.ai-ops.yaml', 'index': store.common(case['root']) / 'index'}
    path = paths[part]
    path.write_bytes(path.read_bytes() + b'\nchanged target')
    with pytest.raises(ValueError, match='CAS conflict|source inventory unavailable'):
        loss.apply(case['root'], value, quiescent_window=True)
    assert not (store.common(case['root']) / store.AREA).exists()


@pytest.mark.parametrize('phase', ['before-link', 'after-link'])
@pytest.mark.parametrize('action', ['disposition', 'intake'])
def test_actual_process_exit_inside_atomic_create_reconciles_known_payload(case, tmp_path, phase, action):
    receipt = committed(case) if action == 'intake' else None
    snapshot = tmp_path / 'crash-snapshot.json'
    checksum = store.create(snapshot, captured(case)) if action == 'disposition' else None
    script = f"""
import os
from pathlib import Path
from ai_ops_kit.lifecycle import session_loss as loss, session_loss_store as store, session_loss_intake as intake
original = store.io.os.link
def stop_before_or_after(source, target, *args, **kwargs):
    if target == {'intake-intent.json' if action == 'intake' else 'intent.json'!r}:
        if {phase!r} == 'after-link':
            original(source, target, *args, **kwargs)
        os._exit(91)
    return original(source, target, *args, **kwargs)
store.io.os.link = stop_before_or_after
if {action!r} == 'disposition':
    loss.apply(Path({str(case['root'])!r}), store.document(Path({str(snapshot)!r}), {checksum!r}), quiescent_window=True)
else:
    intake.intake(Path({str(case['new'])!r}), 'codex', {SESSION!r}, 'New explicit qualification', {receipt['receipt'] if receipt else None!r}, {receipt['receipt_sha256'] if receipt else None!r}, quiescent_window=True)
"""
    result = subprocess.run([sys.executable, '-c', script], cwd=case['root'],
                            env=dict(os.environ, PYTHONPATH=str(Path(sessions.__file__).resolve().parents[2])), capture_output=True)
    assert result.returncode == 91, result.stderr.decode()
    if action == 'disposition':
        receipt = loss.reconcile(case['root'], case['request'], quiescent_window=True)
        assert receipt['status'] == 'lost_not_accepted'
    else:
        directory = Path(receipt['receipt']).parent
        allocated = store.known_intent(directory, 'intake-intent.json')['task']['request_id']
        with pytest.raises(ValueError):
            new_intake(case, receipt)
        with pytest.raises(ValueError, match='incomplete'):
            sessions.load(case['new'], 'codex', SESSION, missing_ok=True)
        task = intake.reconcile(case['new'], receipt['receipt'], receipt['receipt_sha256'], quiescent_window=True)
        assert task['request_id'] == allocated
        assert sessions.load(case['new'], 'codex', SESSION) == task
    assert protected(case) == case['before']


def test_fresh_canonical_registration_preserves_raw_old_row_and_copy_claim(case):
    receipt = committed(case)
    task = new_intake(case, receipt)
    assert active_work.register(case['registry'], 'session-' + task['request_id'], 'new-fixture', ['src'],
                                SESSION, child_root=case['new']) == 0
    rows = yaml.safe_load(case['registry'].read_text())['active']
    assert next(row for row in rows if row['id'] == case['row']['id']) == case['row']
    assert sum(row['id'] == 'session-' + task['request_id'] for row in rows) == 1
    assert case['claim'].read_bytes() == case['before'][str(case['claim'])][0]
    assert sessions.load(case['new'], 'codex', SESSION) == task


def test_no_old_runtime_directory_does_not_conflict_with_created_lock_infrastructure(case):
    shutil.rmtree(case['old'] / '.ai/runtime')
    receipt = committed(case)
    assert receipt['accepted'] is False
    assert new_intake(case, receipt)['status'] == 'pending'
    assert not (case['directory'] / 'active.json').exists()


@pytest.mark.parametrize('name', ['requests', 'preparation'])
def test_current_target_request_writers_block_loss_capture(case, name):
    directory = sessions.session_dir(case['root'], 'codex', SESSION)
    with sessions.session_lock(directory / name):
        with pytest.raises(ValueError, match='busy'):
            captured(case)


def test_current_target_installer_barrier_blocks_loss_capture(case):
    with sessions.session_migration_store.barrier(case['root'], exclusive=True):
        with pytest.raises(ValueError, match='busy'):
            captured(case)


def test_normal_intake_cannot_bypass_explicit_lineage_after_committed_loss(case):
    from ai_ops_kit.cli import project_session as cli
    receipt = committed(case)
    with pytest.raises(ValueError, match='explicit after-loss'):
        cli.initial_intake(case['new'], 'codex', SESSION, 'Try ordinary intake')
    assert not (sessions.session_dir(case['new'], 'codex', SESSION) / 'active.json').exists()
    task = new_intake(case, receipt)
    with pytest.raises(ValueError, match='no replacement request'):
        sessions.begin(case['new'], 'codex', SESSION, 'Try replacing unfinished qualification', 'different-turn')
    assert sessions.load(case['new'], 'codex', SESSION) == task


def test_receipt_digest_binds_actual_bytes_even_when_json_meaning_is_unchanged(case):
    receipt = committed(case)
    path = Path(receipt['receipt'])
    original = path.read_bytes()
    path.write_bytes(original + b'\n')
    assert json.loads(path.read_bytes()) == json.loads(original)
    with pytest.raises(ValueError, match='digest mismatch'):
        new_intake(case, receipt)


def test_missing_old_gitignore_does_not_turn_generated_dependencies_into_source_provenance(case):
    (case['old'] / '.gitignore').unlink()
    dependencies = case['old'] / 'node_modules' / 'fixture'
    dependencies.mkdir(parents=True)
    (dependencies / 'generated-link').symlink_to('/not-owned-or-read')
    value = captured(case)
    assert all('node_modules' not in path for path in value['frozen']['source'])
    receipt = loss.apply(case['root'], value, quiescent_window=True)
    assert receipt['accepted'] is False
    assert (dependencies / 'generated-link').is_symlink()
