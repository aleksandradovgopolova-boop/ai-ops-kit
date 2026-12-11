"""Tracked source aliases are data; protected evidence never follows links."""
import hashlib
import os
from pathlib import Path
import stat

import pytest

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_loss as loss
from ai_ops_kit.lifecycle import session_loss_store as store
from test_session_loss import case as _case_fixture, captured, protected

pytestmark = pytest.mark.skipif(os.name != 'posix', reason='POSIX administrative source aliases')
ALIAS = '.ai/project/context/product/ProductVision.md'
TARGET = 'docs/product/PRODUCT_VISION.md'
LITERAL = '../../../../docs/product/PRODUCT_VISION.md'


@pytest.fixture
def case(tmp_path, monkeypatch):
    return _case_fixture.__wrapped__(tmp_path, monkeypatch)


def add_alias(case, *, literal=LITERAL, track_alias=True, track_target=True):
    root = case['root']
    alias, target = root / ALIAS, root / TARGET
    alias.parent.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('Owned project vision.\n')
    alias.symlink_to(literal)
    paths = ([ALIAS] if track_alias else []) + ([TARGET] if track_target else [])
    if paths:
        sessions.git(root, 'add', '--', *paths)
        sessions.git(root, 'commit', '-qm', 'tracked source alias fixture')
    assert alias.is_symlink() and os.readlink(alias) == literal
    if track_alias:
        assert sessions.git(root, 'ls-files', '--stage', '--', ALIAS).startswith('120000 ')
    if track_target:
        assert sessions.git(root, 'ls-files', '--stage', '--', TARGET).startswith('100644 ')
    return alias, target


def no_journal(case):
    assert not (store.common(case['root']) / store.AREA).exists()
    assert protected(case) == case['before']


def test_tracked_internal_alias_is_captured_and_disposition_preserves_it(case):
    alias, target = add_alias(case)
    before = (alias.lstat(), os.readlink(alias), target.read_bytes(), (case['root'] / '.git/index').read_bytes())
    value = captured(case)
    entry = value['frozen']['target']['source'][ALIAS]
    assert entry['kind'] == 'tracked_source_alias'
    assert entry['sha256'] == hashlib.sha256(os.fsencode(LITERAL)).hexdigest()
    assert entry['target_path'] == TARGET
    assert entry['target'] == store.fingerprint(target)
    receipt = loss.apply(case['root'], value, quiescent_window=True)
    assert receipt['status'] == 'lost_not_accepted' and receipt['models'] == 0 and receipt['accepted'] is False
    after = alias.lstat()
    assert (after.st_ino, after.st_mode, after.st_nlink) == (before[0].st_ino, before[0].st_mode, before[0].st_nlink)
    assert os.readlink(alias) == before[1] and target.read_bytes() == before[2]
    assert (case['root'] / '.git/index').read_bytes() == before[3]
    assert protected(case) == case['before']


@pytest.mark.parametrize('part', ['target-bytes', 'target-mode', 'target-delete', 'retarget'])
def test_alias_and_target_changes_are_real_cas_failures_before_journal(case, part):
    alias, target = add_alias(case)
    value = captured(case)
    if part == 'target-bytes':
        target.write_text('Actually changed after capture.\n')
        assert store.fingerprint(target) != value['frozen']['target']['source'][ALIAS]['target']
    elif part == 'target-mode':
        target.chmod(0o600)
        assert store.fingerprint(target)['mode'] != value['frozen']['target']['source'][ALIAS]['target']['mode']
    elif part == 'target-delete':
        target.unlink()
        assert not target.exists()
    else:
        alternative = case['root'] / 'docs/product/OTHER.md'
        alternative.write_text('Another tracked target.\n')
        sessions.git(case['root'], 'add', '--', str(alternative.relative_to(case['root'])))
        sessions.git(case['root'], 'commit', '-qm', 'alternate target fixture')
        alias.unlink()
        alias.symlink_to('../../../../docs/product/OTHER.md')
        assert os.readlink(alias) != LITERAL
    assert sessions.git(case['root'], 'diff', '--name-only', 'HEAD') or part in ('retarget', 'target-mode')
    with pytest.raises((ValueError, OSError)):
        loss.apply(case['root'], value, quiescent_window=True)
    no_journal(case)


@pytest.mark.parametrize('poison', ['absolute-internal', 'escape', 'dangling', 'untracked-alias',
    'untracked-target', 'chain', 'target-parent-link', 'hardlink', 'oversize'])
def test_unsupported_source_aliases_fail_closed_and_preserve_actual_changes(case, poison, tmp_path):
    outside = tmp_path / 'outside-proof.txt'
    outside.write_text('Must not be read or changed.\n')
    literal = str(case['root'] / TARGET) if poison == 'absolute-internal' else LITERAL
    if poison == 'escape':
        literal = os.path.relpath(outside, case['root'] / Path(ALIAS).parent)
    alias, target = add_alias(case, literal=literal, track_alias=poison != 'untracked-alias', track_target=poison != 'untracked-target')
    if poison == 'dangling':
        target.unlink()
    elif poison == 'chain':
        next_target = target.with_name('SECOND.md')
        target.rename(next_target)
        target.symlink_to(next_target.name)
        sessions.git(case['root'], 'add', '--', TARGET, str(next_target.relative_to(case['root'])))
        sessions.git(case['root'], 'commit', '-qm', 'chained target fixture')
    elif poison == 'target-parent-link':
        parent = target.parent
        renamed = parent.with_name('real-product')
        parent.rename(renamed)
        parent.symlink_to(renamed.name)
    elif poison == 'hardlink':
        os.link(target, target.with_name('HARDLINK.md'))
        assert target.stat().st_nlink == 2
    elif poison == 'oversize':
        with target.open('r+b') as handle:
            handle.truncate(store.MAX_FILE + 1)
        assert target.stat().st_size > store.MAX_FILE
    before = (os.readlink(alias), outside.read_bytes(), protected(case))
    with pytest.raises((ValueError, OSError)):
        captured(case)
    assert os.readlink(alias) == before[0] and outside.read_bytes() == before[1]
    assert protected(case) == before[2]
    no_journal(case)


def test_external_alias_is_rejected_without_reading_external_payload(case, tmp_path, monkeypatch):
    outside = tmp_path / 'external-canary.txt'
    outside.write_bytes(b'external payload stays unread')
    add_alias(case, literal=os.path.relpath(outside, case['root'] / Path(ALIAS).parent))
    opened = []
    original = os.open
    def observe(path, flags, *args, **kwargs):
        if os.fspath(path) in (str(outside), outside.name):
            opened.append(os.fspath(path))
            raise AssertionError('external payload must never be opened')
        return original(path, flags, *args, **kwargs)
    monkeypatch.setattr(store.os, 'open', observe)
    with pytest.raises((ValueError, OSError)):
        captured(case)
    assert opened == [] and outside.read_bytes() == b'external payload stays unread'
    no_journal(case)


def test_same_text_link_replacement_during_read_is_not_accepted(case, monkeypatch):
    alias, _ = add_alias(case)
    before_inode = alias.lstat().st_ino
    original, replaced = os.readlink, []
    def replace(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        if os.fspath(path) == alias.name and not replaced:
            alias.rename(alias.with_name('retained-link'))
            alias.symlink_to(LITERAL)
            replaced.append(alias.lstat().st_ino)
        return value
    monkeypatch.setattr(store.os, 'readlink', replace)
    with pytest.raises((ValueError, OSError)):
        captured(case)
    assert replaced and replaced[0] != before_inode
    assert original(alias) == LITERAL
    no_journal(case)


def test_generic_evidence_fingerprint_still_rejects_alias(case):
    alias, _ = add_alias(case)
    with pytest.raises(ValueError, match='without links'):
        store.fingerprint(alias)
    assert stat.S_ISLNK(alias.lstat().st_mode)
    no_journal(case)


def test_link_deletion_during_read_is_failure_not_missing_old_source(case, monkeypatch):
    alias, _ = add_alias(case)
    original, deleted = os.readlink, []
    def remove(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        if os.fspath(path) == alias.name and not deleted:
            alias.unlink()
            deleted.append(True)
        return value
    monkeypatch.setattr(store.os, 'readlink', remove)
    with pytest.raises((ValueError, OSError)):
        captured(case)
    assert deleted == [True] and not os.path.lexists(alias)
    no_journal(case)


@pytest.mark.parametrize('change', ['replace', 'delete', 'bytes'])
def test_target_race_is_rejected_with_actual_fs_mutation(case, monkeypatch, change):
    _, target = add_alias(case)
    inode = target.stat().st_ino
    original, observed, changed = os.fstat, [], []
    def mutate(fd):
        info = original(fd)
        if info.st_ino == inode:
            observed.append(True)
            if len(observed) == 2:
                if change == 'replace':
                    replacement = target.with_name('replacement')
                    replacement.write_text('Changed by concurrent fixture owner.\n')
                    replacement.replace(target)
                elif change == 'delete':
                    target.unlink()
                else:
                    target.write_text('Changed by concurrent fixture owner.\n')
                changed.append(True)
                info = original(fd)
        return info
    monkeypatch.setattr(store.os, 'fstat', mutate)
    with pytest.raises((ValueError, OSError)):
        captured(case)
    assert changed == [True]
    if change == 'replace':
        assert target.stat().st_ino != inode
    elif change == 'delete':
        assert not target.exists()
    else:
        assert target.read_text() == 'Changed by concurrent fixture owner.\n'
    no_journal(case)


@pytest.mark.parametrize('which', ['alias', 'target'])
def test_foreign_source_alias_or_target_is_rejected_before_payload_open(case, monkeypatch, which):
    alias, target = add_alias(case)
    selected = alias if which == 'alias' else target
    original_stat, original_open, observed, opened = os.stat, os.open, [], []
    def foreign(path, *args, **kwargs):
        info = original_stat(path, *args, **kwargs)
        if os.fspath(path) == selected.name and kwargs.get('dir_fd') is not None:
            observed.append(True)
            values = list(info)
            values[4] = os.getuid() + 1
            return os.stat_result(values)
        return info
    def open_target(path, flags, *args, **kwargs):
        if os.fspath(path) == target.name and kwargs.get('dir_fd') is not None:
            opened.append(True)
        return original_open(path, flags, *args, **kwargs)
    monkeypatch.setattr(store.os, 'stat', foreign)
    monkeypatch.setattr(store.os, 'open', open_target)
    with pytest.raises(ValueError, match='bounded owned'):
        captured(case)
    assert observed and opened == []
    no_journal(case)


@pytest.mark.skipif(getattr(os, 'geteuid', lambda: -1)() == 0, reason='root can read files without DAC permissions')
def test_unreadable_target_is_not_captured_as_empty(case):
    _, target = add_alias(case)
    previous = stat.S_IMODE(target.stat().st_mode)
    target.chmod(0)
    try:
        assert stat.S_IMODE(target.stat().st_mode) == 0
        with pytest.raises(PermissionError):
            captured(case)
        assert stat.S_IMODE(target.stat().st_mode) == 0
        no_journal(case)
    finally:
        target.chmod(previous)


def test_target_reads_also_consume_source_inventory_budget(case, monkeypatch):
    add_alias(case)
    arguments = ['-C', str(case['root']), 'ls-files', '-z', '--cached', '--others', '--exclude-standard']
    before = store.source_inventory(case['root'], arguments)
    threshold = sum(value['size'] for value in before.values() if value)
    assert before[ALIAS]['target']['size'] > 0
    monkeypatch.setattr(store, 'MAX_TOTAL', threshold)
    with pytest.raises(ValueError, match='bounded budget'):
        store.source_inventory(case['root'], arguments)
    no_journal(case)


@pytest.mark.parametrize('relative', ['.ai-ops.yaml', 'AGENTS.md', '.codex/settings.json'])
def test_protected_inventory_does_not_accept_source_alias_rules(case, relative):
    _, target = add_alias(case)
    path = case['root'] / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    path.symlink_to(os.path.relpath(target, path.parent))
    assert path.is_symlink()
    with pytest.raises(ValueError, match='without links'):
        store.inventory(case['root'], [relative])
    assert path.is_symlink()
    no_journal(case)


def test_materialized_regular_checkout_keeps_previous_source_representation(case):
    alias, _ = add_alias(case)
    alias.unlink()
    alias.write_bytes(os.fsencode(LITERAL))
    sessions.git(case['root'], 'config', 'core.symlinks', 'false')
    value = captured(case)
    assert value['frozen']['target']['source'][ALIAS] == store.fingerprint(alias)
    assert 'kind' not in value['frozen']['target']['source'][ALIAS]
    no_journal(case)


def test_hardlinked_source_alias_is_not_an_owned_single_link(case):
    alias, _ = add_alias(case)
    duplicate = alias.with_name('SECOND-ALIAS.md')
    os.link(alias, duplicate, follow_symlinks=False)
    assert alias.lstat().st_nlink == duplicate.lstat().st_nlink == 2
    with pytest.raises(ValueError, match='bounded owned link'):
        captured(case)
    assert alias.lstat().st_nlink == 2 and os.readlink(alias) == LITERAL
    no_journal(case)


@pytest.mark.parametrize('literal', [LITERAL + '/', LITERAL + '/../PRODUCT_VISION.md'])
def test_non_normalized_literal_does_not_hide_invalid_kernel_traversal(case, literal):
    alias, target = add_alias(case, literal=literal)
    assert target.is_file() and not alias.exists()  # ENOTDIR despite normalized path naming a file.
    with pytest.raises((ValueError, OSError)):
        captured(case)
    assert os.readlink(alias) == literal
    no_journal(case)


@pytest.mark.parametrize('parent_kind', ['alias', 'target'])
def test_parent_pivot_after_payload_read_is_not_a_stable_source(case, monkeypatch, parent_kind):
    alias, target = add_alias(case)
    original, count, changed = os.readlink, [], []
    moved_parent = alias.parent if parent_kind == 'alias' else target.parent
    retained = moved_parent.with_name(moved_parent.name + '-retained')
    def pivot(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        if os.fspath(path) == alias.name:
            count.append(True)
            if len(count) == 2:
                moved_parent.rename(retained)
                moved_parent.symlink_to(retained.name)
                changed.append(True)
        return value
    monkeypatch.setattr(store.os, 'readlink', pivot)
    with pytest.raises((ValueError, OSError)):
        captured(case)
    assert changed == [True] and moved_parent.is_symlink() and retained.is_dir()
    no_journal(case)
