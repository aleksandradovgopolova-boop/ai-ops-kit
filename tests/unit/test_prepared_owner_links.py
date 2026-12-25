"""Real filesystem boundaries, not field acceptance of the primary session."""
import os

import pytest

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_migration as pending
from ai_ops_kit.lifecycle import session_migration_store as store
from ai_ops_kit.lifecycle import session_prepared_update as update
from test_prepared_session_update import prepared_linked as prepared_fixture, retained
from test_prepared_session_update import stock_prepared as stock_fixture

pytestmark = [pytest.mark.unit, pytest.mark.skipif(os.name == 'nt', reason='POSIX nofollow migration')]


@pytest.fixture
def prepared_linked(tmp_path, monkeypatch):
    return prepared_fixture.__wrapped__(tmp_path, monkeypatch)


@pytest.fixture
def stock_prepared(tmp_path, monkeypatch, request):
    return stock_fixture.__wrapped__(tmp_path, monkeypatch, request)


def owner_link(root):
    path = root / 'ProductVision.md'
    path.symlink_to('missing-owner-target.md')
    sessions.git(root, 'add', 'ProductVision.md')
    return path


def host_tree(root, tmp_path):
    directory = root / '.claude/worktrees/other/node_modules/.bin'
    directory.mkdir(parents=True)
    target = tmp_path / 'outside-target'
    target.write_bytes(b'owner bytes never opened by migration')
    link = directory / 'tool'
    link.symlink_to(target)
    return link, target


def test_capture_preserves_opaque_owner_link_and_does_not_enter_host_tree(prepared_linked, tmp_path, monkeypatch):
    root, task = prepared_linked
    link = owner_link(root)
    host, target = host_tree(root, tmp_path)
    before = retained(root, task)
    # Read before taking the baseline so our own read cannot change atime between stats.
    expected = target.read_bytes()
    target_before = target.stat()
    # Establish the actual old failure before checking the bounded inventory.
    with pytest.raises(OSError):
        store.read(link)
    with pytest.raises(OSError):
        store.inventory(root, ('.claude',))
    original = pending._product_entry
    def audited(path):
        assert '.claude/worktrees/' not in path.relative_to(root).as_posix()
        return original(path)
    monkeypatch.setattr(pending, '_product_entry', audited)
    snapshot = tmp_path / 'opaque.json'
    update.capture(root, 'codex', 'owner', snapshot)
    saved = store.document(snapshot)
    assert saved['context']['product']['ProductVision.md'][2] == 'symlink'
    assert not any(p.startswith('.claude/worktrees/') for p in saved['install'])
    assert retained(root, task) == before
    assert os.readlink(link) == 'missing-owner-target.md'
    assert os.readlink(host) == str(target)
    assert target.stat() == target_before
    assert target.read_bytes() == expected


@pytest.mark.parametrize('change', ['target', 'type', 'refs'])
def test_actual_owner_or_ref_change_refuses_cas(prepared_linked, tmp_path, change):
    root, task = prepared_linked
    link = owner_link(root)
    snapshot = tmp_path / 'before.json'
    update.capture(root, 'codex', 'owner', snapshot)
    saved = store.document(snapshot)
    if change == 'refs':
        sessions.git(root, 'update-ref', 'refs/heads/owner-new-ref', 'HEAD')
        assert 'refs/heads/owner-new-ref' in sessions.git(root, 'show-ref')
    else:
        link.unlink()
        if change == 'target':
            link.symlink_to('different-target')
            assert os.readlink(link) == 'different-target'
        else:
            link.write_bytes(b'real replacement')
            assert not link.is_symlink() and link.read_bytes() == b'real replacement'
    before = retained(root, task)
    with pytest.raises(ValueError, match='changed after capture'):
        update._unchanged(root, saved)
    assert retained(root, task) == before


def test_product_link_parent_and_install_links_still_refused(prepared_linked, tmp_path):
    root, _ = prepared_linked
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'document').write_bytes(b'never enter')
    (root / 'alias').symlink_to(outside, target_is_directory=True)
    sessions.git(root, 'add', 'alias')
    with pytest.raises(OSError):
        pending._product_entry(root / 'alias/document')
    with pytest.raises(OSError):
        store.inventory(root, ('alias',))


def test_tracked_host_product_file_stays_in_cas(prepared_linked, tmp_path):
    root, task = prepared_linked
    host_tree(root, tmp_path)
    path = root / '.claude/worktrees/owner.txt'
    path.write_bytes(b'owner original')
    sessions.git(root, 'add', '-f', '.claude/worktrees/owner.txt')
    snapshot = tmp_path / 'tracked-host.json'
    update.capture(root, 'codex', 'owner', snapshot)
    saved = store.document(snapshot)
    assert '.claude/worktrees/owner.txt' in saved['context']['product']
    path.write_bytes(b'concurrent product change')
    assert path.read_bytes() == b'concurrent product change'
    before = retained(root, task)
    with pytest.raises(ValueError, match='changed after capture'):
        update._unchanged(root, saved)
    assert path.read_bytes() == b'concurrent product change'
    assert retained(root, task) == before


@pytest.mark.parametrize('path', ['.claude', '.claude/worktrees', '.claude/worktrees/other/file',
                                  '.claude/./worktrees', '.'])
def test_incoming_host_worktree_overlap_refused(path):
    with pytest.raises(ValueError, match='host-owned|outside the project'):
        update._check_footprint([path])


@pytest.mark.slow
def test_stock_apply_and_rollback_preserve_links_and_host_tree(stock_prepared, tmp_path):
    from ai_ops_kit.cli import project_session_resume as resume
    root, task, source, revision = stock_prepared
    owner = owner_link(root)
    host, target = host_tree(root, tmp_path)
    # Stage link before capture; index must be byte-identical through install and rollback.
    before = retained(root, task)
    witness = (os.readlink(owner), owner.lstat(), os.readlink(host), host.lstat(), target.read_bytes())
    snapshot = tmp_path / 'stock-links.json'
    captured = update.capture(root, 'codex', 'owner', snapshot)
    result = update.apply(root, snapshot, captured['sha256'], source, revision)
    assert result['phase'] == 'committed' and result['models'] == 0 and result['accepted'] is False
    current = sessions.load(root, 'codex', 'owner')
    assert current['binding'] == task['binding']
    resume.check(root, current)
    assert (os.readlink(owner), owner.lstat(), os.readlink(host), host.lstat(), target.read_bytes()) == witness
    assert update.rollback(root, result['id'], result['plan_sha256'])['phase'] == 'rolled_back'
    assert retained(root, task) == before
    assert (os.readlink(owner), owner.lstat(), os.readlink(host), host.lstat(), target.read_bytes()) == witness


@pytest.mark.slow
def test_actual_probe_overlap_refuses_before_installer(stock_prepared, tmp_path, monkeypatch):
    root, task, source, revision = stock_prepared
    host, target = host_tree(root, tmp_path)
    before = retained(root, task)
    snapshot = tmp_path / 'host-before.json'
    captured = update.capture(root, 'codex', 'owner', snapshot)
    original = "paths = core._footprint_paths() + ["
    assert original in update.PROBE
    monkeypatch.setattr(update, 'PROBE', update.PROBE.replace(
        original, "paths = [Path.cwd() / '.claude/worktrees/other/overwrite'] + core._footprint_paths() + ["))
    with pytest.raises(ValueError, match='host-owned'):
        update.apply(root, snapshot, captured['sha256'], source, revision)
    assert retained(root, task) == before
    assert os.readlink(host) == str(target) and target.read_bytes() == b'owner bytes never opened by migration'
    assert not list((root / store.AREA).glob('*/intent.json'))
    assert not (host.parents[2] / 'overwrite').exists()
