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
    assert json.loads(path.read_text()) == {'phase': 'installing'}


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
