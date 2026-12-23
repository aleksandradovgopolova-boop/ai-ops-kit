"""Bounded rollback evidence keeps changed bytes, not unrelated backup histories."""
import copy
import hashlib
import os
import stat

import pytest

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_migration as pending, session_migration_store as store
from ai_ops_kit.lifecycle import session_prepared_update as update
from test_prepared_session_update import stock_prepared as stock_fixture, retained

pytestmark = pytest.mark.unit


@pytest.fixture
def stock_prepared(tmp_path, monkeypatch, request):
    return stock_fixture.__wrapped__(tmp_path, monkeypatch, request)


def entry(data, mode=0o600):
    return {'data': data, 'mode': mode}


def test_backup_projection_preserves_nonbackup_and_all_changed_leaves():
    description = {'paths':['.ai/managed', '.ai/runtime/backups', '.ai/runtime/backups/skills',
                            '.ai/runtime/backups-old'], 'version':'4.19.1'}
    before = {'.ai/managed/same.py':entry('same'), '.ai/runtime/backups/old':entry('old'),
              '.ai/runtime/backups/changed':entry('before'), '.ai/runtime/backups/removed':entry('remove'),
              '.ai/runtime/backups/mode':entry('same',0o600), '.ai/runtime/backups-old/owner':entry('owner')}
    after = {k:v for k,v in before.items() if not k.endswith('/removed')}
    after.update({'.ai/runtime/backups/changed':entry('after'), '.ai/runtime/backups/new':entry('new'),
                  '.ai/runtime/backups/mode':entry('same',0o640)})
    original = copy.deepcopy((description,before,after))
    desc, old, new = update._rollback_footprint(description,before,after)
    assert (description,before,after) == original
    assert desc['version'] == description['version']
    assert '.ai/runtime/backups' not in desc['paths'] and '.ai/runtime/backups/skills' not in desc['paths']
    assert '.ai/runtime/backups/old' not in old and '.ai/runtime/backups/old' not in new
    for name in ('.ai/runtime/backups/changed','.ai/runtime/backups/removed','.ai/runtime/backups/mode'):
        assert old[name] == before[name] and name in desc['paths']
    for name in ('.ai/runtime/backups/changed','.ai/runtime/backups/new','.ai/runtime/backups/mode'):
        assert new[name] == after[name] and name in desc['paths']
    for name in ('.ai/managed/same.py','.ai/runtime/backups-old/owner'):
        assert old[name] == before[name] and new[name] == after[name]


def test_broader_ancestor_keeps_original_inventory_instead_of_weakening_guard():
    desc = {'paths':['.ai/runtime','.ai/runtime/backups']}
    before = {'.ai/runtime/backups/old':entry('old')}
    assert update._rollback_footprint(desc,before,before) == (desc,before,before)


def fingerprint(path):
    with path.open('rb') as handle:
        digest = hashlib.file_digest(handle,'sha256').hexdigest()
    mode = path.lstat().st_mode
    return digest, stat.S_IMODE(mode), stat.S_IFMT(mode)


@pytest.mark.slow
@pytest.mark.skipif(os.name == 'nt', reason='POSIX prepared update qualification')
def test_large_unchanged_backup_update_commits_and_stock_rollback_works(stock_prepared,tmp_path,monkeypatch):
    from ai_ops_kit.cli import project_session_resume as resume
    root, task, source, revision = stock_prepared
    archive = root/'.ai/runtime/backups/owner-history.bin'
    archive.parent.mkdir(parents=True,exist_ok=True)
    with archive.open('xb') as handle:
        handle.truncate(60*1024*1024)
    archive.chmod(0o640)
    history = root/'.ai/runtime/prior-verification.bin'
    with history.open('xb') as handle:
        handle.truncate(36*1024*1024)
    history_witness = fingerprint(history)
    witness = fingerprint(archive)
    before = retained(root,task)
    captured = update.capture(root,'codex','owner',tmp_path/'snapshot.json')
    calls = []
    actual = sessions.run_process
    def observed(args,*a,**kw):
        result = actual(args,*a,**kw)
        if str(source/'installer/ai_ops.py') in [str(x) for x in args]:
            calls.append(result.returncode)
        return result
    monkeypatch.setattr(sessions,'run_process',observed)
    try:
        result = update.apply(root,tmp_path/'snapshot.json',captured['sha256'],source,revision)
    finally:
        assert calls == [0]  # real successful installer, not a preflight refusal
        assert sessions.binding(root)['managed_sha256'] != task['binding']['managed_sha256']
    assert result['phase'] == 'committed' and result['accepted'] is False and result['models'] == 0
    directory = pending._transaction(root,result['id'])
    intent = store.document(directory/'intent.json')
    plan = pending._checked(directory/'plan.json',result['plan_sha256'])
    assert '.ai/runtime/backups/owner-history.bin' in intent['install_before']
    assert '.ai/runtime/backups/owner-history.bin' not in plan['install_before']
    assert '.ai/runtime/backups/owner-history.bin' not in plan['install_after']
    assert 'snapshot' not in intent and 'snapshot' not in plan
    assert intent['snapshot_ref'] == plan['snapshot_ref'] == 'snapshot.json'
    snapshot_path = directory/'snapshot.json'
    assert fingerprint(snapshot_path)[0] == captured['sha256'] == plan['snapshot_sha256']
    (tmp_path/'snapshot.json').unlink()  # rollback must not depend on transient caller evidence.
    initial_backup_bytes = len(intent['install_before']['.ai/runtime/backups/owner-history.bin']['data'])
    assert initial_backup_bytes + snapshot_path.stat().st_size > store.LIMIT  # lower bound for old inline intent
    assert initial_backup_bytes * 2 > store.LIMIT  # old rollback plan duplicated unchanged backup bytes
    assert all((directory/name).stat().st_size <= store.LIMIT == 128*1024*1024
               for name in ('snapshot.json', 'intent.json', 'plan.json'))
    assert fingerprint(history) == history_witness
    del intent, plan
    current = sessions.load(root,'codex','owner')
    assert current['binding'] == task['binding']
    resume.check(root,current)
    assert fingerprint(archive) == witness
    assert update.rollback(root,result['id'],result['plan_sha256'])['phase'] == 'rolled_back'
    assert retained(root,task) == before and fingerprint(archive) == witness
    assert fingerprint(history) == history_witness


@pytest.mark.slow
@pytest.mark.skipif(os.name == 'nt', reason='POSIX prepared update qualification')
def test_concurrent_edit_after_projection_refuses_task_cas(stock_prepared,tmp_path,monkeypatch):
    root, task, source, revision = stock_prepared
    before = retained(root,task)
    captured = update.capture(root,'codex','owner',tmp_path/'before.json')
    actual = update._rollback_footprint
    owner = root/'result.txt'
    old = owner.read_bytes()
    def concurrent(*args):
        result = actual(*args)
        owner.write_bytes(old+b'concurrent owner edit\n')
        assert owner.read_bytes() != old
        return result
    monkeypatch.setattr(update,'_rollback_footprint',concurrent)
    with pytest.raises(ValueError,match='owner files outside stock footprint changed'):
        update.apply(root,tmp_path/'before.json',captured['sha256'],source,revision)
    assert sessions.binding(root)['managed_sha256'] != task['binding']['managed_sha256']
    assert retained(root,task) == before
    assert owner.read_bytes() == old+b'concurrent owner edit\n'
