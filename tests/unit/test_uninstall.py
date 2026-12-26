"""Удаление проверенной установки: реальные файлы, preview, отказ без потери данных."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from tests.unit._installer_helpers import _make_child_repo, _tree_digest

KIT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.unit


def command(root, *args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', AI_OPS_HOME=str(KIT))
    env.pop('CODEX_HOME', None)
    return subprocess.run([sys.executable, str(KIT / 'installer/ai_ops.py'), *args],
                          cwd=root, env=env, capture_output=True, text=True, timeout=150)


def _install(tmp_path):
    from installer import uninstall_ops
    if not uninstall_ops._supported():
        pytest.skip('descriptor-safe apply is explicitly unsupported on this platform')
    root = _make_child_repo(tmp_path / 'child')
    (root / 'CLAUDE.md').write_bytes(b'# Owner instructions\n')
    settings = root / '.claude/settings.json'
    settings.parent.mkdir()
    settings.write_text(json.dumps({'hooks': {'PostToolUse': [
        {'hooks': [{'type': 'command', 'command': 'echo owner-hook'}]}]}}), encoding='utf-8')
    settings.chmod(0o640)
    (root / 'CLAUDE.md').chmod(0o600)
    original = {str(p.relative_to(root)): p.read_bytes() for p in [root / 'CLAUDE.md', settings]}
    result = command(root, 'init', '.')
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / '.ai/managed/ai_ops_kit/engine/ai_ops_run.py').is_file()
    return root, original


@pytest.fixture
def fresh_installed(tmp_path):
    return _install(tmp_path)


@pytest.fixture(scope='module')
def installed_seed(tmp_path_factory):
    from installer import uninstall_ops as u
    base = tmp_path_factory.mktemp('uninstall-seed')
    current, seed = base / 'current', base / 'pristine'
    root, original = _install(current)
    record = u._read_record(root)
    # Ownership is bound to the absolute root; an update stamp also binds inode/ctime.
    assert record['root'] == str(root.resolve()) and record['update_stamp'] is None
    shutil.copytree(current, seed, symlinks=True)
    return current, seed, root, original


@pytest.fixture
def installed(installed_seed):
    current, seed, root, original = installed_seed
    # Restore the entire isolated parent, including the private Git ledger, at its own path.
    # Never adjust the ledger or share inodes; a test may mutate siblings and install modes.
    shutil.rmtree(current)
    shutil.copytree(seed, current, symlinks=True)
    return root, dict(original)


def preview(root):
    before = _tree_digest(root)
    result = command(root, 'uninstall')
    assert result.returncode == 0, result.stdout + result.stderr
    assert _tree_digest(root) == before
    digest = re.search(r'План SHA256: ([a-f0-9]{64})', result.stdout)
    assert digest, result.stdout
    return digest.group(1)


def test_inventory_reads_each_entry_once_and_retains_original_bytes(tmp_path, monkeypatch):
    from installer import uninstall_ops as u
    if not u._supported():
        pytest.skip('descriptor-safe inventory is explicitly unsupported on this platform')
    root = tmp_path.resolve()
    managed = root / '.ai' / 'managed'
    managed.mkdir(parents=True)
    (managed / 'asset').write_bytes(b'asset\r\n')
    (root / '.ai' / 'owner').write_bytes(b'owner')
    seen = []
    read = u._SafeTree.read

    def observe(self, relative, *, content=False):
        seen.append((relative, content))
        return read(self, relative, content=content)

    monkeypatch.setattr(u._SafeTree, 'read', observe)
    entries = u._inventory(root, ('.ai/managed',))
    assert [p for p in entries] == ['.ai', '.ai/managed', '.ai/managed/asset']
    assert entries['.ai/managed/asset']['data'] == 'YXNzZXQNCg=='
    assert [call for call in seen if call[0] in entries] == [(path, True) for path in entries]


@pytest.mark.parametrize(('relative', 'error'), [
    ('.ai/managed/../owner', 'недопустимый путь'),
    ('.ai/managed', 'символическая ссылка'),
    ('.ai/managed/asset', 'символическая ссылка'),
])
def test_inventory_refuses_invalid_paths_and_dangling_symlinks(tmp_path, relative, error):
    from installer import uninstall_ops as u
    if not u._supported():
        pytest.skip('descriptor-safe inventory is explicitly unsupported on this platform')
    root = tmp_path.resolve()
    (root / '.ai').mkdir()
    (root / '.ai/managed').symlink_to('missing', target_is_directory=True)
    with pytest.raises(ValueError, match=error):
        u._inventory(root, (relative,))


def test_preview_then_apply_removes_real_kit_and_preserves_owner(fresh_installed):
    root, original = fresh_installed
    own = root / '.ai/custom/owner.txt'
    own.write_bytes(b'never delete')
    project = root / '.ai/project/owner.txt'
    project.write_bytes(b'product data')
    digest = preview(root)
    result = command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', digest)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (root / '.ai/managed').exists()
    assert not (root / 'ai-ops').exists()
    assert not (root / '.ai-ops.yaml').exists()
    assert own.read_bytes() == b'never delete' and project.read_bytes() == b'product data'
    for name, body in original.items():
        assert (root / name).read_bytes() == body
    assert (root / 'CLAUDE.md').stat().st_mode & 0o777 == 0o600
    assert (root / '.claude/settings.json').stat().st_mode & 0o777 == 0o640
    assert 'удал' in result.stdout.casefold()


def test_changed_input_after_preview_blocks_all_writes(installed):
    root, _ = installed
    digest = preview(root)
    p = root / 'CLAUDE.md'
    p.write_bytes(p.read_bytes() + b'\n# new owner change\n')
    before = _tree_digest(root)
    result = command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', digest)
    assert result.returncode == 2
    assert _tree_digest(root) == before
    assert 'ничего' in result.stdout.casefold()


def test_uninstall_help_and_unknown_flags_do_not_mutate(installed):
    root, _ = installed
    before = _tree_digest(root)
    assert command(root, 'uninstall', '--help').returncode == 0
    assert command(root, 'uninstall', '--force').returncode == 2
    assert command(root, 'uninstall', '--apply').returncode == 2
    assert _tree_digest(root) == before


def test_legacy_without_ownership_record_is_not_guessed(tmp_path):
    root = _make_child_repo(tmp_path / 'legacy')
    managed = root / '.ai/managed'
    managed.mkdir(parents=True)
    (managed / 'owner.txt').write_bytes(b'unknown ownership')
    before = _tree_digest(root)
    result = command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', '0' * 64)
    assert result.returncode == 2
    assert _tree_digest(root) == before
    assert 'неизвест' in result.stdout.casefold() or 'учёт' in result.stdout.casefold()


def core():
    from installer import ai_ops
    return ai_ops._core()


def test_real_active_session_prevents_uninstall(installed):
    from ai_ops_kit.lifecycle import project_session
    root, _ = installed
    task = project_session.begin(root, 'codex', 'uninstall-active-test', 'Задача ещё не завершена')
    assert task['status'] in ('pending', 'blocked')
    assert len(task['request_id']) == 32
    before = _tree_digest(root)
    result = command(root, 'uninstall')
    assert result.returncode == 2 and 'незавершён' in result.stdout
    assert _tree_digest(root) == before


def test_tampered_relative_path_does_not_escape(installed):
    from installer import uninstall_ops as u
    root, _ = installed
    outside = root.parent / 'outside.txt'
    outside.write_bytes(b'outside must survive')
    store = u._store(root)
    doc = json.loads(store.read_bytes())
    doc['entries']['../outside.txt'] = {'before': None, 'after': None}
    store.write_text(json.dumps(doc), encoding='utf-8')
    before = _tree_digest(root)
    result = command(root, 'uninstall')
    assert result.returncode == 2 and 'путь' in result.stdout
    assert outside.read_bytes() == b'outside must survive'
    assert _tree_digest(root) == before


@pytest.mark.parametrize('failure', ['file-write', 'final-receipt'])
def test_partial_failure_restores_files_and_ready_record(installed, monkeypatch, failure):
    from installer import uninstall_ops as u
    root, _ = installed
    before = _tree_digest(root)
    record_before = u._store(root).read_bytes()
    digest, _ = u.plan(root, core())
    witnessed = []
    if failure == 'file-write':
        put = u._SafeTree.put

        def fail_once(self, relative, value, **kwargs):
            if relative.endswith('engine/ai_ops_run.py') and not kwargs.get('rollback') and not witnessed:
                journal = json.loads(u._store(root).read_bytes())
                assert journal['state'] == 'applying' and journal['recovery']
                witnessed.append(relative)
                raise OSError('injected write error')
            return put(self, relative, value, **kwargs)
        monkeypatch.setattr(u._SafeTree, 'put', fail_once)
    else:
        save = u._save

        def fail_receipt(path, record):
            if record['state'] == 'uninstalled' and not witnessed:
                witnessed.append('final receipt')
                raise OSError('injected receipt error')
            return save(path, record)
        monkeypatch.setattr(u, '_save', fail_receipt)
    with pytest.raises(u.UninstallFailed, match='восстановлены'):
        u.apply(root, core(), digest['sha256'])
    assert witnessed
    assert _tree_digest(root) == before
    assert u._store(root).read_bytes() == record_before


def test_unsupported_apply_refuses_before_writes(tmp_path, monkeypatch):
    from installer import uninstall_ops as u
    root = _make_child_repo(tmp_path / 'unsupported')
    before = _tree_digest(root)
    monkeypatch.setattr(u, '_supported', lambda: False)
    assert u.cli(['--apply', '--quiescent-window', '--plan-sha256', '0' * 64], root, core()) == 2
    assert _tree_digest(root) == before


def test_symlink_swap_cannot_redirect_write(installed, monkeypatch):
    from installer import uninstall_ops as u
    root, _ = installed
    outside = root.parent / 'external'
    outside.mkdir()
    target = root / '.claude/commands'
    sample = next(target.glob('*.md'))
    sentinel = outside / sample.name
    sentinel.write_bytes(b'outside sentinel')
    retained = root / 'retained-commands'
    original = {p.name: p.read_bytes() for p in target.glob('*.md')}
    digest, _ = u.plan(root, core())
    put = u._SafeTree.put
    witnessed = []

    def swap(self, relative, value, **kwargs):
        if relative.startswith('.claude/commands/') and not witnessed and not kwargs.get('rollback'):
            target.rename(retained)
            target.symlink_to(outside, target_is_directory=True)
            witnessed.append(relative)
        return put(self, relative, value, **kwargs)
    monkeypatch.setattr(u._SafeTree, 'put', swap)
    with pytest.raises(u.UninstallFailed, match='восстановлены'):
        u.apply(root, core(), digest['sha256'])
    assert witnessed and sentinel.read_bytes() == b'outside sentinel'
    assert {p.name: p.read_bytes() for p in retained.glob('*.md')} == original


def test_installed_shell_entry_reaches_read_only_preview(installed):
    root, _ = installed
    before = _tree_digest(root)
    env = dict(os.environ, AI_OPS_HOME=str(KIT), AI_OPS_PYTHON=sys.executable,
               PYTHONDONTWRITEBYTECODE='1')
    env.pop('CODEX_HOME', None)
    result = subprocess.run([str(root / 'ai-ops'), 'uninstall'], cwd=root, env=env,
                            capture_output=True, text=True, timeout=150)
    assert result.returncode == 0 and 'План SHA256:' in result.stdout, result.stdout + result.stderr
    assert _tree_digest(root) == before


def test_cancel_rolls_back_real_files(installed, monkeypatch):
    from installer import uninstall_ops as u
    root, _ = installed
    before = _tree_digest(root)
    result, _ = u.plan(root, core())
    put = u._SafeTree.put
    witnessed = []

    def cancel(self, relative, value, **kwargs):
        if relative.endswith('engine/ai_ops_run.py') and not kwargs.get('rollback') and not witnessed:
            witnessed.append(relative)
            raise KeyboardInterrupt('synthetic cancellation')
        return put(self, relative, value, **kwargs)
    monkeypatch.setattr(u._SafeTree, 'put', cancel)
    with pytest.raises(KeyboardInterrupt):
        u.apply(root, core(), result['sha256'])
    assert witnessed and _tree_digest(root) == before
    assert json.loads(u._store(root).read_bytes())['state'] == 'ready'


def test_incomplete_rollback_keeps_recovery_journal_and_forbids_retry(installed, monkeypatch):
    from installer import uninstall_ops as u
    root, _ = installed
    result, _ = u.plan(root, core())
    before = _tree_digest(root)
    put = u._SafeTree.put
    written = []

    def fail(self, relative, value, **kwargs):
        if self.root == root and not kwargs.get('rollback'):
            written.append(relative)
            if len(written) == 3:
                raise OSError('synthetic initial write failure')
        if kwargs.get('rollback') and relative == '.ai-ops.yaml':
            raise OSError('synthetic rollback failure')
        return put(self, relative, value, **kwargs)
    monkeypatch.setattr(u._SafeTree, 'put', fail)
    with pytest.raises(RuntimeError, match='recovery journal'):
        u.apply(root, core(), result['sha256'])
    record = json.loads(u._store(root).read_bytes())
    assert '.ai-ops.yaml' in written
    assert not (root / '.ai-ops.yaml').exists()
    after = _tree_digest(root)
    del before['.ai-ops.yaml']
    assert after == before, 'остальные файлы должны восстановиться после одного отказа rollback'
    assert record['state'] == 'recovery_required' and len(record['recovery_errors']) == 1
    assert record['recovery']
    with pytest.raises(ValueError, match='неполный/неоднозначный'):
        u.plan(root, core())


def test_optional_undo_snapshot_does_not_block_existing_owner_skill_alias(tmp_path):
    root = _make_child_repo(tmp_path / 'alias-project')
    owner = root / 'owner-skill'
    owner.mkdir()
    (owner / 'SKILL.md').write_bytes(b'Owner skill; never touch')
    skills = root / '.claude/skills'
    skills.mkdir(parents=True)
    (skills / 'owner-alias').symlink_to('../../owner-skill', target_is_directory=True)
    result = command(root, 'init', '.')
    assert result.returncode == 0, result.stdout + result.stderr
    assert (skills / 'owner-alias').is_symlink()
    assert (owner / 'SKILL.md').read_bytes() == b'Owner skill; never touch'
    assert (root / '.ai/managed/ai_ops_kit/engine/ai_ops_run.py').exists()
    before = _tree_digest(root)
    refusal = command(root, 'uninstall')
    assert refusal.returncode == 2 and _tree_digest(root) == before


def test_stock_update_keeps_original_uninstall_baseline(fresh_installed):
    root, original = fresh_installed
    result = command(root, 'update', '--in-place', '--allow-untagged')
    assert result.returncode == 0, result.stdout + result.stderr
    digest = preview(root)
    result = command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', digest)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (root / '.ai/managed').exists()
    for name, body in original.items():
        assert (root / name).read_bytes() == body


def test_update_never_adopts_owner_changes_as_kit_owned(fresh_installed):
    root, _ = fresh_installed
    path = root / 'CLAUDE.md'
    path.write_bytes(path.read_bytes() + b'\n# owner added after init\n')
    result = command(root, 'update', '--in-place', '--allow-untagged')
    assert result.returncode == 0, result.stdout + result.stderr
    assert b'# owner added after init' in path.read_bytes()
    before = _tree_digest(root)
    refusal = command(root, 'uninstall')
    assert refusal.returncode == 2 and _tree_digest(root) == before


def test_reinstall_after_successful_uninstall_keeps_history(fresh_installed):
    from installer import uninstall_ops as u
    root, original = fresh_installed
    first = preview(root)
    assert command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', first).returncode == 0
    assert command(root, 'init', '.').returncode == 0
    second = preview(root)
    assert command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', second).returncode == 0
    for name, body in original.items():
        assert (root / name).read_bytes() == body
    history = u._store(root).parent / 'uninstall-history'
    assert list(history.glob('*.json'))
    assert all(json.loads(p.read_bytes())['state'] == 'uninstalled' for p in history.glob('*.json'))


def test_orphaned_session_evidence_blocks_preview(installed):
    from ai_ops_kit.lifecycle import project_session
    root, _ = installed
    task = project_session.begin(root, 'codex', 'orphan-uninstall-test', 'Не терять незавершённую задачу')
    pointer = project_session.session_dir(root, 'codex', 'orphan-uninstall-test') / 'active.json'
    assert (pointer.parent / (task['request_id'] + '.json')).exists()
    pointer.unlink()
    before = _tree_digest(root)
    result = command(root, 'uninstall')
    assert result.returncode == 2 and 'нет active.json' in result.stdout
    assert _tree_digest(root) == before


def test_explicit_quiescent_window_is_required(installed):
    root, _ = installed
    digest = preview(root)
    before = _tree_digest(root)
    result = command(root, 'uninstall', '--apply', '--plan-sha256', digest)
    assert result.returncode == 2 and '--quiescent-window' in result.stdout
    assert _tree_digest(root) == before


def test_claim_writer_lock_blocks_actual_apply(installed):
    from installer import uninstall_ops as u
    root, _ = installed
    digest = preview(root)
    engine = root / '.ai/managed/ai_ops_kit/engine/ai_ops_run.py'
    before = engine.read_bytes()
    record = u._store(root).read_bytes()
    with u._claim_locks(root):
        result = command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', digest)
    assert result.returncode == 2 and 'занято другой операцией' in result.stdout
    assert engine.read_bytes() == before and u._store(root).read_bytes() == record


def test_partial_execution_has_exit_one(installed, monkeypatch, capsys):
    from installer import uninstall_ops as u
    root, _ = installed
    digest = preview(root)

    def incomplete(*args):
        raise u.UninstallFailed('recovery_required')
    monkeypatch.setattr(u, 'apply', incomplete)
    assert u.cli(['--apply', '--quiescent-window', '--plan-sha256', digest], root, core()) == 1
    assert 'Применение не завершено' in capsys.readouterr().out


def test_product_package_cannot_shadow_verified_installer_runtime(installed):
    root, _ = installed
    digest = preview(root)
    shadow = root.parent / 'foreign-package'
    package = shadow / 'ai_ops_kit'
    package.mkdir(parents=True)
    sentinel = root.parent / 'foreign-code-ran'
    (package / '__init__.py').write_text(
        f"from pathlib import Path\nPath({str(sentinel)!r}).write_text('foreign code ran')\nraise RuntimeError('foreign package')\n",
        encoding='utf-8')
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
               PYTHONPATH=str(shadow) + os.pathsep + str(KIT))
    env.pop('CODEX_HOME', None)
    result = subprocess.run([sys.executable, str(KIT / 'installer/ai_ops.py'), 'uninstall',
                             '--apply', '--quiescent-window', '--plan-sha256', digest],
                            cwd=root, env=env, capture_output=True, text=True, timeout=150)
    assert not sentinel.exists(), 'исполнялся чужой package вместо проверенного source Кита'
    assert result.returncode == 0, result.stdout + result.stderr


def test_intent_directory_is_synced_before_first_product_write(installed, monkeypatch):
    from installer import uninstall_ops as u
    root, _ = installed
    digest, _ = u.plan(root, core())
    synced, witnessed = [], []
    sync, put = u.os.fsync, u._SafeTree.put
    store = u._store(root)
    parent = store.parent.stat()
    expected_directory = (parent.st_dev, parent.st_ino)

    def observed_sync(fd):
        result = sync(fd)
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) == expected_directory:
            if json.loads(store.read_bytes())['state'] == 'applying':
                synced.append(expected_directory)
        return result

    def observed_put(self, relative, value, **kwargs):
        if self.root == root and not kwargs.get('rollback') and not witnessed:
            assert synced, 'directory containing applying intent must be fsynced first'
            assert json.loads(store.read_bytes())['state'] == 'applying'
            witnessed.append(relative)
        return put(self, relative, value, **kwargs)
    monkeypatch.setattr(u.os, 'fsync', observed_sync)
    monkeypatch.setattr(u._SafeTree, 'put', observed_put)
    u.apply(root, core(), digest['sha256'])
    assert witnessed


def test_preloaded_foreign_package_is_refused_before_effects(installed):
    root, _ = installed
    digest = preview(root)
    package = root.parent / 'loaded-foreign-package'
    package.mkdir()
    (package / '__init__.py').write_text('FOREIGN_PACKAGE = True\n', encoding='utf-8')
    script = """
import importlib.util, sys
from pathlib import Path
package = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location('ai_ops_kit', package / '__init__.py', submodule_search_locations=[str(package)])
foreign = importlib.util.module_from_spec(spec)
sys.modules['ai_ops_kit'] = foreign
spec.loader.exec_module(foreign)
assert foreign.FOREIGN_PACKAGE
spec = importlib.util.spec_from_file_location('uninstall_entry', sys.argv[2])
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
raise SystemExit(installer.main(['ai-ops', 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', sys.argv[3]]))
"""
    before = _tree_digest(root)
    result = subprocess.run([sys.executable, '-c', script, str(package), str(KIT / 'installer/ai_ops.py'), digest],
                            cwd=root, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'),
                            capture_output=True, text=True, timeout=150)
    assert result.returncode == 2 and 'уже загружен другой источник' in result.stdout
    assert _tree_digest(root) == before


def test_read_only_git_bookkeeping_does_not_block_normal_init(tmp_path):
    from installer import uninstall_ops as u
    if not u._supported() or os.geteuid() == 0:
        pytest.skip('requires real POSIX directory permissions')
    root = _make_child_repo(tmp_path / 'restricted-git')
    private = root / '.git/ai-ops'
    private.mkdir(mode=0o500)
    try:
        with pytest.raises(PermissionError):
            (private / 'permission-probe').write_bytes(b'forbidden')
        result = command(root, 'init', '.')
        assert result.returncode == 0, result.stdout + result.stderr
        assert (root / '.ai/managed/ai_ops_kit/engine/ai_ops_run.py').exists()
        assert not (private / 'uninstall.json').exists()
        assert 'Учёт' in result.stdout
    finally:
        private.chmod(0o700)


def test_read_only_git_bookkeeping_does_not_block_normal_update(fresh_installed):
    from installer import uninstall_ops as u
    if os.geteuid() == 0:
        pytest.skip('requires real POSIX directory permissions')
    root, _ = fresh_installed
    private = u._store(root).parent
    previous = u._store(root).read_bytes()
    private.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            (private / 'permission-probe').write_bytes(b'forbidden')
        result = command(root, 'update', '--in-place', '--force')
        assert result.returncode == 0, result.stdout + result.stderr
        assert u._store(root).read_bytes() == previous
        assert 'Учёт безопасного удаления не завершён' in result.stdout
        assert (root / '.ai/managed/ai_ops_kit/engine/ai_ops_run.py').is_file()
        refused = command(root, 'uninstall')
        assert refused.returncode == 2 and 'обновление не связано' in refused.stdout
    finally:
        private.chmod(0o700)


def test_saved_preparing_cannot_become_ownership_proof_on_update(installed):
    from installer import uninstall_ops as u
    root, _ = installed
    record = u._read_record(root)
    record['state'] = 'preparing'
    u._save(u._store(root), record)
    owner = root / 'CLAUDE.md'
    owner.write_bytes(owner.read_bytes() + b'\n# owner after interrupted record\n')
    context = u.begin(root, core())
    assert context['record']['uncertain'] is True
    u.finish(context)
    with pytest.raises(ValueError, match='неполный/неоднозначный'):
        u.plan(root, core())
    assert owner.read_bytes().endswith(b'# owner after interrupted record\n')


@pytest.mark.parametrize('state', ['applying', 'recovery_required'])
def test_optional_bookkeeping_never_hides_pending_uninstall(installed, state):
    from installer import uninstall_ops as u
    root, _ = installed
    record = u._read_record(root)
    record['state'] = state
    u._save(u._store(root), record)
    before = _tree_digest(root)
    with pytest.raises(u.UninstallRecoveryPending):
        u.begin(root, core())
    assert _tree_digest(root) == before


def test_malformed_optional_record_does_not_block_initial_install(tmp_path):
    from installer import uninstall_ops as u
    if not u._supported():
        pytest.skip('descriptor-safe bookkeeping unavailable')
    root = _make_child_repo(tmp_path / 'malformed-record')
    private = root / '.git/ai-ops'
    private.mkdir()
    (private / 'uninstall.json').write_bytes(b'[]\n')
    result = command(root, 'init', '.')
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / '.ai/managed/ai_ops_kit/engine/ai_ops_run.py').exists()
    assert (private / 'uninstall.json').read_bytes() == b'[]\n'
    assert command(root, 'uninstall').returncode == 2


@pytest.mark.parametrize('damage', [
    {'entries': {'CLAUDE.md': {'before': None}}},
    {'entries': {'CLAUDE.md': []}},
    {'initial': []},
    {'initial': {'CLAUDE.md': {'kind': 'file', 'mode': 0o600, 'sha256': 'a' * 64}}},
])
def test_nested_malformed_record_disables_bookkeeping_and_refuses_uninstall(installed, damage, capsys):
    from installer import uninstall_ops as u
    root, _ = installed
    record = u._read_record(root)
    record.update(damage)
    u._save(u._store(root), record)
    before = _tree_digest(root)
    assert u.begin(root, core()) is None
    assert 'Учёт безопасного удаления недоступен' in capsys.readouterr().out
    with pytest.raises(ValueError):
        u.plan(root, core())
    assert _tree_digest(root) == before


@pytest.mark.parametrize('fail_final', [False, True])
def test_existing_skill_directory_permissions_are_restored_or_rolled_back(tmp_path, monkeypatch, fail_final):
    from installer import uninstall_ops as u
    if not u._supported():
        pytest.skip('descriptor-safe apply unavailable')
    root = _make_child_repo(tmp_path / 'owner-skill')
    skill = root / '.claude/skills/repo-onboarding'
    skill.mkdir(parents=True)
    owner_text = b'Owner skill before installation\n'
    (skill / 'SKILL.md').write_bytes(owner_text)
    (skill / 'SKILL.md').chmod(0o600)
    removed = skill / 'original-empty-directory'
    removed.mkdir(mode=0o500)
    src = KIT / 'skills/repo-onboarding'
    original_mode = 0o700 if src.stat().st_mode & 0o777 != 0o700 else 0o750
    skill.chmod(original_mode)
    result = command(root, 'init', '.')
    assert result.returncode == 0, result.stdout + result.stderr
    installed_mode = skill.stat().st_mode & 0o777
    installed_file_mode = (skill / 'SKILL.md').stat().st_mode & 0o777
    assert installed_mode != original_mode, 'real stock init must change the original directory mode'
    assert not removed.exists(), 'stock init must actually remove the original extra directory'
    digest, _ = u.plan(root, core())
    before, saved = _tree_digest(root), u._store(root).read_bytes()
    if fail_final:
        save = u._save
        observed_modes = []
        def failed_receipt(path, record):
            if record['state'] == 'uninstalled':
                observed_modes.append(skill.stat().st_mode & 0o777)
                raise OSError('receipt failure after directory restoration')
            return save(path, record)
        monkeypatch.setattr(u, '_save', failed_receipt)
        with pytest.raises(u.UninstallFailed):
            u.apply(root, core(), digest['sha256'])
        assert observed_modes == [original_mode], 'directory restoration must precede the injected failure'
        assert _tree_digest(root) == before and u._store(root).read_bytes() == saved
        assert skill.stat().st_mode & 0o777 == installed_mode
        assert (skill / 'SKILL.md').stat().st_mode & 0o777 == installed_file_mode
        assert not removed.exists()
    else:
        u.apply(root, core(), digest['sha256'])
        assert (skill / 'SKILL.md').read_bytes() == owner_text
        assert skill.stat().st_mode & 0o777 == original_mode
        assert (skill / 'SKILL.md').stat().st_mode & 0o777 == 0o600
        assert removed.is_dir() and removed.stat().st_mode & 0o777 == 0o500


def test_corrupted_original_file_kind_is_refused_before_apply(installed):
    from installer import uninstall_ops as u
    root, _ = installed
    record = u._read_record(root)
    record['entries']['CLAUDE.md']['before']['kind'] = 'directory'
    u._save(u._store(root), record)
    before = _tree_digest(root)
    with pytest.raises(ValueError):
        u.plan(root, core())
    assert _tree_digest(root) == before and (root / 'CLAUDE.md').is_file()


def _untracked(root):
    result = subprocess.run(['git', '-C', str(root), 'ls-files', '--others', '--exclude-standard'],
                            capture_output=True, text=True, check=True)
    return result.stdout.splitlines()


def _history_repo(tmp_path, name):
    from installer import uninstall_ops
    if not uninstall_ops._supported():
        pytest.skip('descriptor-safe apply is explicitly unsupported on this platform')
    root = _make_child_repo(tmp_path / name)
    (root / '.gitignore').write_text('owner-cache/\n', encoding='utf-8')
    (root / 'owner-cache').mkdir()
    (root / 'owner-cache' / 'note.txt').write_text('owner cache\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(root), 'add', '.gitignore'], check=True)
    subprocess.run(['git', '-C', str(root), 'commit', '-qm', 'owner ignore'], check=True)
    result = command(root, 'init', '.')
    assert result.returncode == 0, result.stdout + result.stderr
    result = command(root, 'update', '--in-place', '--allow-untagged')
    assert result.returncode == 0, result.stdout + result.stderr
    backups = sorted((root / '.ai/runtime/backups').rglob('*'))
    files = [p for p in backups if p.is_file()]
    assert files, 'local update must leave backup files before uninstall'
    ignored = subprocess.run(['git', '-C', str(root), 'check-ignore', '-q', str(files[0].relative_to(root))])
    assert ignored.returncode == 0
    return root, {str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mode) for p in files}


def test_uninstall_keeps_local_history_out_of_git(tmp_path):
    root, before = _history_repo(tmp_path, 'history-kept')
    owner_ignore = (root / '.gitignore').read_bytes()
    assert b'owner-cache/' in owner_ignore and b'.ai/runtime/backups/' in owner_ignore
    digest = preview(root)
    result = command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', digest)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / '.gitignore').read_bytes() == b'owner-cache/\n'
    visible = _untracked(root)
    assert not [path for path in visible if path.startswith('.ai/runtime/backups/')
                or path.startswith('.ai/runtime/')]
    for relative, (body, mode) in before.items():
        path = root / relative
        assert path.read_bytes() == body and path.stat().st_mode == mode
    assert subprocess.run(['git', '-C', str(root), 'check-ignore', '-q', 'owner-cache/note.txt']).returncode == 0


def test_uninstall_refusal_does_not_hide_or_expose_history(tmp_path):
    root, before = _history_repo(tmp_path, 'history-refused')
    digest = preview(root)
    (root / 'CLAUDE.md').write_bytes((root / 'CLAUDE.md').read_bytes() + b'\n# changed\n')
    snapshot = _tree_digest(root)
    ignore_before = (root / '.ai/runtime/.gitignore').read_bytes()
    result = command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', digest)
    assert result.returncode == 2
    assert _tree_digest(root) == snapshot
    assert (root / '.ai/runtime/.gitignore').read_bytes() == ignore_before
    assert (root / '.gitignore').read_bytes() != b'owner-cache/\n'
    for relative, (body, mode) in before.items():
        path = root / relative
        assert path.read_bytes() == body and path.stat().st_mode == mode
    assert not [path for path in _untracked(root) if path.startswith('.ai/runtime/backups/')]


def test_uninstall_history_ignore_rolls_back_with_the_rest(tmp_path, monkeypatch):
    from installer import uninstall_ops as u
    root, before = _history_repo(tmp_path, 'history-rollback')
    digest = preview(root)
    installed_ignore = (root / '.gitignore').read_bytes()
    runtime_ignore = (root / '.ai/runtime/.gitignore').read_bytes()
    original = u._save

    def fail_final(path, record):
        if record.get('state') == 'uninstalled':
            raise OSError('journal unavailable')
        return original(path, record)

    monkeypatch.setattr(u, '_save', fail_final)
    with pytest.raises(u.UninstallFailed):
        u.apply(root, core(), digest)
    assert (root / '.ai/managed').is_dir()
    assert (root / '.gitignore').read_bytes() == installed_ignore
    assert (root / '.ai/runtime/.gitignore').read_bytes() == runtime_ignore
    for relative, (body, mode) in before.items():
        path = root / relative
        assert path.read_bytes() == body and path.stat().st_mode == mode


def test_owner_runtime_ignore_keeps_its_own_lines(tmp_path):
    from installer import uninstall_ops
    if not uninstall_ops._supported():
        pytest.skip('descriptor-safe apply is explicitly unsupported on this platform')
    root = _make_child_repo(tmp_path / 'owner-runtime-ignore')
    runtime = root / '.ai/runtime'
    runtime.mkdir(parents=True)
    (runtime / '.gitignore').write_text('owner-note.txt\n', encoding='utf-8')
    (runtime / 'owner-note.txt').write_text('keep\n', encoding='utf-8')
    result = command(root, 'init', '.')
    assert result.returncode == 0, result.stdout + result.stderr
    digest = preview(root)
    result = command(root, 'uninstall', '--apply', '--quiescent-window', '--plan-sha256', digest)
    assert result.returncode == 0, result.stdout + result.stderr
    text = (root / '.ai/runtime/.gitignore').read_text(encoding='utf-8')
    assert text.startswith('owner-note.txt\n')
    assert (root / '.ai/runtime/owner-note.txt').read_text(encoding='utf-8') == 'keep\n'
    assert subprocess.run(['git', '-C', str(root), 'check-ignore', '-q', '.ai/runtime/owner-note.txt']).returncode == 0


def test_real_file_directory_transition_is_explicitly_unsupported(tmp_path):
    from installer import uninstall_ops as u
    if not u._supported():
        pytest.skip('descriptor-safe apply unavailable')
    root = _make_child_repo(tmp_path / 'type-transition')
    old = root / '.claude/skills/repo-onboarding/SKILL.md'
    old.mkdir(parents=True)
    (old / 'owner.txt').write_bytes(b'original directory data')
    result = command(root, 'init', '.')
    assert result.returncode == 0, result.stdout + result.stderr
    assert old.is_file(), 'stock init must really change the original directory into a file'
    before = _tree_digest(root)
    refusal = command(root, 'uninstall')
    assert refusal.returncode == 2 and 'смена типа' in refusal.stdout
    assert _tree_digest(root) == before
