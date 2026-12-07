"""Native Windows regression tests for the two hook locks and immutable input receipts."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from ai_ops_kit.lifecycle import project_session as sessions, session_migration_store as storage
from ai_ops_kit.shared import lifecycle_store

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='requires native Win32 file sharing')


def test_two_writers_share_migration_barrier_but_same_session_refuses(tmp_path):
    path = tmp_path / 'requests'
    with storage.barrier(tmp_path), storage.barrier(tmp_path), sessions.session_lock(path):
        with pytest.raises(ValueError, match="другой процесс"):
            with sessions.session_lock(path):
                pytest.fail("duplicate session writer acquired lock")
        with pytest.raises(ValueError, match="busy"):
            with storage.barrier(tmp_path, exclusive=True):
                pytest.fail("concurrent migration acquired barrier")
    with storage.barrier(tmp_path, exclusive=True), sessions.session_lock(path):
        assert path.with_suffix('.lock').is_file()


def test_windows_barrier_rejects_unfinished_journal(tmp_path):
    path = tmp_path / storage.AREA / 'transaction' / 'journal.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'phase': 'installing'}), encoding='utf-8')
    with pytest.raises(ValueError, match="incomplete state migration"):
        with storage.barrier(tmp_path):
            pytest.fail("unfinished migration permitted a writer")
    assert json.loads(path.read_text(encoding="utf-8")) == {'phase': 'installing'}


def test_windows_create_only_receipts_are_utf8_and_never_overwritten(tmp_path):
    name = 'ввод/receipt.json'
    data = {name: 'привет'}
    assert lifecycle_store.durable_create_batch(tmp_path, data)['created'] == [name]
    assert (tmp_path / name).read_bytes() == 'привет'.encode()
    assert lifecycle_store.durable_create_batch(tmp_path, data) == {'ok': True, 'created': []}
    assert not lifecycle_store.durable_create_batch(tmp_path, {name: 'другой'})['ok']
    assert (tmp_path / name).read_bytes() == 'привет'.encode()


def test_windows_create_only_rejects_directory_junction(tmp_path):
    outside = tmp_path / 'outside'
    outside.mkdir()
    root = tmp_path / 'root'
    root.mkdir()
    junction = root / 'redirect'
    subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(outside)],
                   check=True, stdout=subprocess.PIPE)
    try:
        result = lifecycle_store.durable_create_batch(root, {'redirect/payload': 'x'})
        assert not result['ok']
        assert not (outside / 'payload').exists()
    finally:
        junction.rmdir()


def test_windows_releases_session_lock_when_owner_exits(tmp_path):
    lock_path = tmp_path / 'requests'
    command = ('import os,sys; from ai_ops_kit.lifecycle.project_session import session_lock; '
               'lock=session_lock(sys.argv[1]); lock.__enter__(); os._exit(0)')
    subprocess.run([sys.executable, '-c', command, str(lock_path)], check=True, timeout=15)
    with sessions.session_lock(lock_path):
        assert lock_path.with_suffix('.lock').is_file()


def test_active_locks_allow_durable_create_and_update_inside_pinned_directory(tmp_path):
    root = tmp_path / 'repo'
    root.mkdir()
    directory = root / '.ai/runtime/sessions/project-test'
    target = directory / 'request.json'
    with storage.barrier(root), sessions.session_lock(directory / 'requests'):
        assert lifecycle_store.durable_write_json(target, {'status': 'pending'}) == {'ok': True}
        assert lifecycle_store.durable_write_json(target, {'status': 'running'}) == {'ok': True}
        assert json.loads(target.read_bytes()) == {'status': 'running'}
        with pytest.raises(PermissionError):
            directory.rename(directory.with_name('moved'))


@pytest.mark.parametrize('name', ['/foo', 'C:foo'])
def test_windows_create_only_refuses_anchored_relative_paths(tmp_path, name):
    result = lifecycle_store.durable_create_batch(tmp_path, {name: 'x'})
    assert not result['ok'] and result['created'] == []


def test_windows_reused_create_only_file_must_be_synced(tmp_path, monkeypatch):
    data = {'receipt': 'same'}
    assert lifecycle_store.durable_create_batch(tmp_path, data)['ok']
    def fail_sync(fd):
        raise OSError('injected flush failure')
    monkeypatch.setattr(os, 'fsync', fail_sync)
    result = lifecycle_store.durable_create_batch(tmp_path, data)
    assert not result['ok'] and 'injected flush failure' in result['error']
    assert (tmp_path / 'receipt').read_bytes() == b'same'


def test_hook_times_lock_acquisition_and_disarms_before_writing(tmp_path, monkeypatch):
    import contextlib
    names = []
    original = lifecycle_store.windows_lock_file

    @contextlib.contextmanager
    def observe(path, **kwargs):
        assert sessions.session_migration_store._reading.get()
        names.append(path.name)
        with original(path, **kwargs):
            yield

    monkeypatch.setattr(lifecycle_store, 'windows_lock_file', observe)
    with sessions.hook_read_budget(on_blocked_read=lambda: None):
        with storage.barrier(tmp_path), sessions.session_lock(tmp_path / 'requests'):
            assert not sessions.session_migration_store._reading.get()
            assert lifecycle_store.durable_write_json(tmp_path / 'written.json', {'saved': True})['ok']
    assert names == ['writer.lock', 'requests.lock']
