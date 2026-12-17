"""Локальная обратимость подтверждённой установки; owner-зоны не являются footprint удаления.

До первого init сохраняем исходные байты в приватном git-dir, не в tracked дереве.
Preview не пишет. Apply принимает только digest того же плана и проверяет drift до записи.
Без первоначального учёта не угадываем, какие общие файлы раньше принадлежали владельцу.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
import sys
import uuid


DIRECTORIES = ('.ai/managed', '.ai/generated', '.claude/skills', '.claude/commands',
               '.qwen/commands', '.cursor/commands')
FILES = ('ai-ops', '.ai-ops.yaml', 'AGENTS.md', 'CLAUDE.md', '.gitignore', '.gitattributes',
         'AI-OPS-ONBOARDING.md', '.claude/settings.json', '.codex/hooks.json',
         '.cursor/rules/ai-ops-kit.mdc', '.ai/runtime/skill-prints.json',
         '.ai/runtime/ci-templates.json', '.ai/runtime/.gitignore')
LIMIT = 32 * 1024 * 1024
PARENTS = ('.ai', '.ai/runtime', '.claude', '.qwen', '.cursor', '.cursor/rules', '.codex',
           '.github', '.github/workflows')
# После удаления корневой блок кита снимается вместе с установкой. Локальная история
# остаётся на диске, поэтому эти же пути прячет вложенный ignore самой runtime-папки.
_LOCAL_HISTORY_IGNORE = ('backups/', 'last-update-report.json', 'sessions/', 'setup/',
                         'active-work.yaml', '*.lock', '**/*.lock', '.gitignore')
_LOCAL_HISTORY_NAMES = {'backups', 'last-update-report.json', 'sessions', 'setup', 'active-work.yaml'}


class UninstallFailed(RuntimeError):
    """Применение началось, но готовности нет; CLI возвращает 1, не «не исполнено»."""


class UninstallRecoveryPending(ValueError):
    """Известное незавершённое удаление нельзя скрывать необязательностью учёта."""


@contextlib.contextmanager
def _claim_locks(root):
    """Same canonical → legacy carrier order as active_work._claim_lock; never wait forever."""
    import fcntl
    common = Path(_git(root, 'rev-parse', '--git-common-dir'))
    if not common.is_absolute():
        common = root / common
    with contextlib.ExitStack() as held:
        for base, relative in ((common.resolve(), 'ai-ops/active-work.yaml.lock'),
                               (root, '.ai/runtime/active-work.yaml.lock')):
            tree = held.enter_context(_SafeTree(base))
            parent, name = tree.location(relative, create=True)
            fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         mode=0o600, dir_fd=parent)
            held.callback(os.close, fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError('небезопасный lock активных работ')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _supported():
    return (hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY')
            and all(f in os.supports_dir_fd for f in (os.open, os.stat, os.unlink, os.mkdir, os.rmdir, os.rename)))


class _SafeTree:
    """Keep directory handles; a later symlink never redirects a read/write or rollback."""

    def __init__(self, root):
        if not _supported():
            raise ValueError('безопасный учёт/удаление на этой платформе пока недоступны; ничего не изменено')
        source = str(Path(__file__).resolve().parents[1])
        known = sys.modules.get('ai_ops_kit')
        if known is not None and (not getattr(known, '__file__', None)
                or Path(known.__file__).resolve() != Path(source) / 'ai_ops_kit/__init__.py'):
            raise ValueError('уже загружен другой источник Кита; вызовите uninstall отдельной командой из актуального клона')
        sys.path[:] = [source, *[p for p in sys.path if p != source]]
        self.root = Path(root)
        self.fds = {}

    def __enter__(self):
        self.fds[''] = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        return self

    def __exit__(self, *exc):
        for fd in reversed(list(self.fds.values())):
            os.close(fd)

    def directory(self, relative='', *, create=False):
        current = ''
        for part in PurePosixPath(relative).parts:
            if part in ('', '.', '..') or '/' in part or '\\' in part:
                raise ValueError('небезопасный компонент пути')
            parent = current
            current = parent + '/' + part if parent else part
            if current not in self.fds:
                if create:
                    try:
                        os.mkdir(part, mode=0o700, dir_fd=self.fds[parent])
                        os.fsync(self.fds[parent])
                    except FileExistsError:
                        pass
                self.fds[current] = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                           dir_fd=self.fds[parent])
        return self.fds[current]

    def location(self, relative, *, create=False):
        path = PurePosixPath(relative)
        return self.directory(path.parent.as_posix() if len(path.parts) > 1 else '', create=create), path.name

    def read(self, relative, *, content=False):
        try:
            parent, name = self.location(relative)
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return None
        mode = stat.S_IMODE(info.st_mode)
        if stat.S_ISDIR(info.st_mode):
            return {'kind': 'directory', 'mode': mode}
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT or mode & 0o7000:
            raise ValueError(f'небезопасный тип/размер/режим файла: {relative}')
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            opened = os.fstat(fd)
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                raise ValueError('файл изменился при открытии')
            chunks, size = [], 0
            while True:
                chunk = os.read(fd, min(65536, LIMIT + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > LIMIT:
                    raise ValueError('превышен бюджет чтения')
            final = os.fstat(fd)
            if (final.st_size, final.st_mtime_ns) != (opened.st_size, opened.st_mtime_ns):
                raise ValueError('файл изменился при чтении')
        finally:
            os.close(fd)
        data = b''.join(chunks)
        out = {'kind': 'file', 'mode': mode, 'sha256': _sha(data)}
        if content:
            out['data'] = base64.b64encode(data).decode('ascii')
        return out

    def walk(self, relative):
        yield relative
        state = self.read(relative)
        if state and state['kind'] == 'directory':
            for name in sorted(os.listdir(self.directory(relative))):
                yield from self.walk(relative + '/' + name)

    def put(self, relative, value, *, rollback=False):
        parent, name = self.location(relative, create=value is not None)
        if not rollback:
            # Recheck the namespace, but perform the mutation on the pinned original handle.
            fresh = os.dup(self.fds[''])
            try:
                for part in PurePosixPath(relative).parts[:-1]:
                    next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fresh)
                    os.close(fresh)
                    fresh = next_fd
                a, b = os.fstat(fresh), os.fstat(parent)
                if (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino):
                    raise ValueError('родительский каталог изменился перед записью')
            finally:
                os.close(fresh)
        if value is None:
            try:
                info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                (os.rmdir if stat.S_ISDIR(info.st_mode) else os.unlink)(name, dir_fd=parent)
                os.fsync(parent)
            except FileNotFoundError:
                pass
            return
        if value['kind'] == 'directory':
            try:
                os.mkdir(name, mode=value['mode'], dir_fd=parent)
                os.fsync(parent)
            except FileExistsError:
                pass
            fd = self.directory(relative)
            if not rollback:
                actual, pinned = os.stat(name, dir_fd=parent, follow_symlinks=False), os.fstat(fd)
                if (actual.st_dev, actual.st_ino) != (pinned.st_dev, pinned.st_ino):
                    raise ValueError('каталог изменился перед восстановлением прав')
            os.fchmod(fd, value['mode'])
            os.fsync(fd)
            return
        data = base64.b64decode(value['data'], validate=True)
        temporary = '.ai-ops-uninstall-' + uuid.uuid4().hex
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     mode=0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fchmod(stream.fileno(), value['mode'])
                os.fsync(stream.fileno())
            os.rename(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
        finally:
            try:
                os.unlink(temporary, dir_fd=parent)
            except FileNotFoundError:
                pass


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _git(root, *args):
    result = subprocess.run(['git', '-C', str(root), *args], capture_output=True, timeout=15)
    if result.returncode:
        raise ValueError('не прочитано состояние Git; проверьте git status и повторите preview')
    return result.stdout.decode('utf-8').strip()


def _store(root):
    directory = Path(_git(root, 'rev-parse', '--absolute-git-dir'))
    return directory / 'ai-ops' / 'uninstall.json'


def _read_record(root):
    path = _store(root)
    with _SafeTree(path.parent.parent) as tree:
        value = tree.read('ai-ops/uninstall.json', content=True)
    if value is None:
        return None
    if value['kind'] != 'file':
        raise ValueError('повреждён локальный учёт установки')
    record = json.loads(base64.b64decode(value['data']))
    if not isinstance(record, dict):
        raise ValueError('повреждён локальный учёт установки')
    return record


def _allowed(relative, roots):
    if not isinstance(relative, str):
        return False
    p = PurePosixPath(relative)
    return (isinstance(relative, str) and p.as_posix() == relative and not p.is_absolute()
            and all(v not in ('', '.', '..', '.git') for v in p.parts)
            and '\\' not in relative
            and (relative in PARENTS or any(relative == r or relative.startswith(r + '/') for r in roots)))


def _path(root, relative, roots):
    if not _allowed(relative, roots):
        raise ValueError(f'недопустимый путь в учёте: {relative!r}')
    p = root / relative
    for candidate in [root, *reversed(p.parents), p]:
        if candidate != root and root not in candidate.parents:
            continue
        if candidate.is_symlink():
            raise ValueError(f'символическая ссылка: {relative}; ничего не изменено')
    return p


def _signature(value):
    return {k: v for k, v in value.items() if k != 'data'} if value else None


def _inventory(root, roots):
    out, total = {}, 0
    with _SafeTree(root) as tree:
        for relative in [*PARENTS, *roots]:
            candidates = [relative] if relative in PARENTS else tree.walk(relative)
            for rel in candidates:
                _path(root, rel, roots)
                value = tree.read(rel, content=True)
                if value is None:
                    continue
                if rel in PARENTS and value['kind'] != 'directory':
                    raise ValueError(f'{rel}: родитель install footprint не каталог')
                total += len(value.get('data', ''))
                if len(out) >= 20000 or total > LIMIT:
                    raise ValueError('слишком большой install footprint')
                out[rel] = value
    return out


def _roots(core):
    # CI names/destinations come from the same inventory as delivery, not a second list.
    ci = []
    for name in core.CI_TEMPLATES:
        relative = '.github/' + '/'.join(core.CI_TEMPLATE_DEST.get(name, ('workflows', name)))
        ci.extend([relative, relative + '.before-ai-ops-update'])
    return sorted(set(DIRECTORIES + FILES + tuple(ci)))


def _save(path, record):
    # Per-worktree git metadata: not exportable through a product commit or git clone.
    with _SafeTree(path.parent.parent) as tree:
        data = _json(record) + b'\n'
        if len(data) > LIMIT:
            raise ValueError('локальный учёт превышает бюджет; запись не начата')
        tree.put('ai-ops/uninstall.json', {'kind': 'file', 'mode': 0o600,
                 'data': base64.b64encode(data).decode('ascii')})


def _update_stamp(root):
    # Bind optional bookkeeping to the existing mandatory update report, including rewrites
    # with identical contents. A failed ledger save must never leave old ownership reusable.
    with _SafeTree(root) as tree:
        relative = '.ai/runtime/last-update-report.json'
        value = tree.read(relative)
        if value is None:
            return None
        if value['kind'] != 'file':
            raise ValueError('небезопасный отчёт обновления')
        parent, name = tree.location(relative)
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        return dict(value, device=info.st_dev, inode=info.st_ino,
                    mtime_ns=info.st_mtime_ns, ctime_ns=info.st_ctime_ns)


def _validate_record(record, root, roots):
    def state(value, *, content):
        if value is None:
            return
        if (not isinstance(value, dict) or value.get('kind') not in ('file', 'directory')
                or type(value.get('mode')) is not int or not 0 <= value['mode'] <= 0o777):
            raise ValueError('повреждён тип/режим записи установки')
        if value['kind'] == 'directory' and set(value) != {'kind', 'mode'}:
            raise ValueError('повреждена запись каталога установки')
        if value['kind'] == 'file':
            digest = value.get('sha256')
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
                raise ValueError('повреждён digest записи установки')
            if content:
                if not isinstance(value.get('data'), str):
                    raise ValueError('нет исходных байтов установки')
                raw = base64.b64decode(value['data'], validate=True)
                if len(raw) > LIMIT or _sha(raw) != digest:
                    raise ValueError('повреждены исходные байты установки')

    if record.get('schema_version') != 1 or not isinstance(record.get('entries'), dict):
        raise ValueError('повреждён локальный учёт установки')
    for relative, entry in record['entries'].items():
        _path(root, relative, roots)
        if not isinstance(entry, dict) or not {'before', 'after'} <= entry.keys():
            raise ValueError('повреждена запись установки')
        state(entry['before'], content=True)
        state(entry['after'], content=False)
        if entry['before'] and entry['after'] and entry['before']['kind'] != entry['after']['kind']:
            raise ValueError(f'{relative}: смена типа файл/каталог пока не поддержана')
    if 'initial' in record:
        if not isinstance(record['initial'], dict):
            raise ValueError('повреждён исходный снимок установки')
        for relative, value in record['initial'].items():
            _path(root, relative, roots)
            state(value, content=True)


def begin(root, core, *, initial=False, interrupted=False):
    """Снимок ДО механической установки; update не создаёт выдуманный baseline для legacy."""
    try:
        return _begin(root, core, initial=initial, interrupted=interrupted)
    except UninstallRecoveryPending:
        raise
    except (OSError, ValueError, subprocess.TimeoutExpired):
        print('Учёт безопасного удаления недоступен; обычная установка/обновление продолжается без подтверждения обратимости.')
        return None


def _begin(root, core, *, initial=False, interrupted=False):
    if not _supported():
        return None  # Existing Windows init/update retain their previous behaviour.
    root = Path(root).resolve()
    path = _store(root)
    roots = _roots(core)
    record = _read_record(root)
    if initial and record is not None and record.get('state') == 'uninstalled':
        if record.get('root') != str(root):
            print('Учёт удаления относится к другой рабочей копии; обычное обновление продолжается без переноса прав владения.')
            return None
        data = _json(record) + b'\n'
        with _SafeTree(path.parent.parent) as tree:
            tree.put('ai-ops/uninstall-history/' + _sha(data) + '.json',
                     {'kind': 'file', 'mode': 0o600, 'data': base64.b64encode(data).decode('ascii')})
        record = None
    if record is not None:
        if record.get('root') != str(root):
            print('Учёт удаления относится к другой рабочей копии; обычное обновление продолжается без переноса прав владения.')
            return None
        if record.get('state') in ('applying', 'recovery_required'):
            raise UninstallRecoveryPending('есть незавершённое удаление; сначала восстановите его по локальному журналу')
        if record.get('state') not in ('ready', 'preparing'):
            raise ValueError('неполный локальный учёт установки')
        _validate_record(record, root, roots)
        if record.get('update_stamp') != _update_stamp(root):
            record['uncertain'] = True
        if initial or record.get('state') == 'preparing':
            # Stock retry init remains available, but cannot retrospectively attest ownership.
            record['uncertain'] = True
    try:
        before = _inventory(root, roots)
    except (OSError, ValueError):
        # Optional uninstall bookkeeping cannot make a previously supported init/update fail.
        # Unknown paths are never recorded as owned; uninstall still refuses absent/drifted evidence.
        print('Учёт безопасного удаления недоступен для этого footprint; обычная установка/обновление продолжается.')
        return None
    if record is None and initial:
        record = {'schema_version': 1, 'root': str(root), 'state': 'preparing',
                  'roots': roots, 'entries': {}, 'initial': before,
                  'uncertain': interrupted}
        _save(path, record)
    elif record is None:
        return None
    return {'record': record, 'before': before, 'roots': roots, 'path': path, 'root': root}


def finish(context):
    if context is None:
        return
    try:
        _finish(context)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        context['record']['uncertain'] = True
        try:
            _save(context['path'], context['record'])
        except (OSError, ValueError):
            pass  # Stale fingerprints/preparing remain untrusted, never adopt new owner bytes.
        print('Учёт безопасного удаления не завершён; установка/обновление выполнено без подтверждения обратимости.')


def _finish(context):
    record = context['record']
    before = context['before']
    after = _inventory(context['root'], context['roots'])
    entries = record['entries']
    initial = record.pop('initial', None)
    baseline = initial if initial is not None else before
    for relative in sorted(set(baseline) | set(after) | set(entries)):
        current_before, current_after = before.get(relative), after.get(relative)
        old = entries.get(relative)
        if old and _signature(current_before) != old['after']:
            record['uncertain'] = True   # owner changes never become silently Kit-owned on update
        if old or _signature(baseline.get(relative)) != _signature(current_after):
            entries[relative] = {'before': old['before'] if old else baseline.get(relative),
                                 'after': _signature(current_after)}
    record.update(state='ready', roots=context['roots'], update_stamp=_update_stamp(context['root']))
    _save(context['path'], record)


def _load(root, core):
    record = _read_record(root)
    if record is None:
        raise ValueError('нет первоначального учёта установки')
    roots = _roots(core)
    if (record.get('schema_version') != 1 or record.get('root') != str(root)
            or record.get('state') != 'ready' or record.get('uncertain') is not False
            or not isinstance(record.get('entries'), dict)):
        raise ValueError('учёт установки неполный/неоднозначный; ничего не изменено')
    _validate_record(record, root, roots)
    if 'update_stamp' not in record or record['update_stamp'] != _update_stamp(root):
        raise ValueError('обновление не связано с локальным учётом; ничего не изменено')
    return record


def _active(root):
    with _SafeTree(root) as tree:
        try:
            names = os.listdir(tree.directory('.ai/runtime/sessions'))
        except FileNotFoundError:
            names = []
        if len(names) > 10000:
            raise ValueError('слишком много записей сессий')
        for name in names:
            if not name.startswith('project-'):
                continue
            pointer = '.ai/runtime/sessions/' + name + '/active.json'
            value = tree.read(pointer, content=True)
            if value is None:
                names = os.listdir(tree.directory('.ai/runtime/sessions/' + name))
                if any((len(n) > 32 and n[32] == '.' and all(c in '0123456789abcdef' for c in n[:32]))
                       or n in ('process.stdout.log', 'process.stderr.log') for n in names):
                    raise ValueError('нет active.json при сохранённой работе; удаление запрещено')
                continue
            request = json.loads(base64.b64decode(value['data'])).get('request_id')
            if not isinstance(request, str) or len(request) != 32 or any(c not in '0123456789abcdef' for c in request):
                raise ValueError('повреждена привязка активной сессии')
            path = '.ai/runtime/sessions/' + name + '/' + request + '.json'
            task = tree.read(path, content=True)
            if task is None:
                raise ValueError('нет файла активной задачи')
            doc = json.loads(base64.b64decode(task['data']))
            if doc.get('request_id') != request or doc.get('status') not in ('accepted', 'cancelled'):
                raise ValueError('есть незавершённая задача; завершите её перед удалением')
        if tree.read('.ai/runtime/install-in-progress') is not None:
            raise ValueError('установка не завершена; сначала восстановите init')
        _active_claims(tree.read('.ai/runtime/active-work.yaml', content=True), root)
    common = Path(_git(root, 'rev-parse', '--git-common-dir'))
    if not common.is_absolute():
        common = root / common
    with _SafeTree(common.resolve()) as tree:
        _active_claims(tree.read('ai-ops/active-work.yaml', content=True), root)


def _active_claims(value, root):
    if value is None:
        return
    import yaml
    try:
        doc = yaml.safe_load(base64.b64decode(value['data']))
    except yaml.YAMLError:
        raise ValueError('повреждён реестр активных работ') from None
    if not isinstance(doc, dict) or not isinstance(doc.get('active'), list):
        raise ValueError('повреждён реестр активных работ')
    for entry in doc['active']:
        if not isinstance(entry, dict):
            raise ValueError('неизвестное состояние активной работы')
        if entry.get('status') in ('done', 'cancelled', 'finished'):
            continue
        worktree = entry.get('worktree')
        if worktree is None or Path(worktree).resolve() == root:
            raise ValueError('есть активная/неизвестная работа; сначала завершите её')


def plan(root, core):
    root = Path(root).resolve()
    record = _load(root, core)
    _active(root)
    actions = []
    with _SafeTree(root) as tree:
        for relative, entry in sorted(record['entries'].items()):
            _path(root, relative, _roots(core))
            current = tree.read(relative)
            if current != entry['after']:
                raise ValueError(f'{relative}: изменён после установки; ничего не изменено')
            if _signature(entry['before']) != current:
                actions.append({'path': relative, 'action': 'restore' if entry['before'] else 'remove'})
    result = {'root': str(root), 'record_sha256': _sha(_json(record)), 'actions': actions}
    result['sha256'] = _sha(_json(result))
    return result, record


def _rollback(tree, undo, written, directories):
    old, done, errors = dict(undo), set(written), []
    # Restore writable installed modes before files; new original directories are private
    # scratch until their restored children have been removed in reverse order.
    modes = [(rel, old[rel] or {'kind': 'directory', 'mode': 0o700})
             for rel in directories if rel in done]
    files = [(rel, value) for rel, value in reversed(undo)
             if value is None or value['kind'] != 'directory']
    for relative, value in [*modes, *files]:
        if relative not in done:
            continue
        try:
            tree.put(relative, value, rollback=True)
        except BaseException as exc:  # noqa: BLE001 — finish rollback even after cancellation; never report partial recovery as PASS
            errors.append({'path': relative, 'error': type(exc).__name__})
    return errors


def _leftover_local_history(tree):
    runtime = tree.read('.ai/runtime')
    if runtime is None:
        return False
    if runtime['kind'] != 'directory':
        raise ValueError('.ai/runtime: небезопасный тип; локальная история не спрятана')
    names = os.listdir(tree.directory('.ai/runtime'))
    return any(name in _LOCAL_HISTORY_NAMES or name.endswith('.lock') for name in names)


def _keep_local_history_ignored(tree):
    """Спрятать оставшуюся локальную историю, не трогая восстановленный .gitignore владельца."""
    if not _leftover_local_history(tree):
        return None
    relative = '.ai/runtime/.gitignore'
    current = tree.read(relative, content=True)
    if current is not None and current['kind'] != 'file':
        raise ValueError(f'{relative}: небезопасный тип; локальная история не спрятана')
    previous = base64.b64decode(current['data'], validate=True) if current else b''
    try:
        text = previous.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError(f'{relative}: не текст; локальная история не спрятана') from None
    missing = [rule for rule in _LOCAL_HISTORY_IGNORE if rule not in text.splitlines()]
    if current is not None and not missing:
        return None
    if previous and not previous.endswith(b'\n'):
        previous += b'\n'
    if previous:
        body = previous + ('\n'.join(missing) + '\n').encode('utf-8')
    else:
        body = ('# Локальная история Кита остаётся на этой машине.\n'
                + '\n'.join(_LOCAL_HISTORY_IGNORE) + '\n').encode('utf-8')
    mode = current['mode'] if current else 0o600
    tree.put(relative, {'kind': 'file', 'mode': mode,
                        'data': base64.b64encode(body).decode('ascii')})
    return relative


def apply(root, core, expected):
    current, record = plan(root, core)
    if current['sha256'] != expected:
        raise ValueError('план изменился; повторите preview; ничего не изменено')
    directories, undo = [], []
    with _SafeTree(root) as tree:
        for action in current['actions']:
            relative = action['path']
            value = tree.read(relative, content=True)
            if _signature(value) != record['entries'][relative]['after']:
                raise ValueError('входы изменились перед подготовкой удаления')
            undo.append((relative, value))
            if value and value['kind'] == 'directory':
                tree.directory(relative)  # Pin original directories for mode rollback, including empty ones.
        transaction = dict(record, state='applying', plan_sha256=expected,
                           recovery=[{'path': rel, 'before': value} for rel, value in undo])
        _save(_store(root), transaction)  # Durable rollback bytes BEFORE the first product write.
        written = []
        try:
            for action in current['actions']:
                relative = action['path']
                entry = record['entries'][relative]
                now = tree.read(relative, content=True)
                if _signature(now) != entry['after']:
                    raise ValueError(f'{relative}: состояние изменилось перед записью')
                if (now and now['kind'] == 'directory') or (entry['before'] and entry['before']['kind'] == 'directory'):
                    directories.append(relative)
                    if now is None:
                        written.append(relative)
                        tree.put(relative, dict(entry['before'], mode=0o700))
                    continue
                written.append(relative)
                tree.put(relative, entry['before'])
            for relative in reversed(directories):
                if record['entries'][relative]['before']:
                    if relative not in written:
                        written.append(relative)
                    tree.put(relative, record['entries'][relative]['before'])
            previous_ignore = tree.read('.ai/runtime/.gitignore', content=True)
            kept = _keep_local_history_ignored(tree)
            if kept:
                undo.append((kept, previous_ignore))
                written.append(kept)
            _save(_store(root), dict(record, state='uninstalled'))
        except BaseException as cause:
            errors = _rollback(tree, undo, written, directories)
            if errors:
                transaction.update(state='recovery_required', recovery_errors=errors)
                try:
                    _save(_store(root), transaction)
                except (OSError, ValueError) as journal_error:
                    raise UninstallFailed('частичный откат; исход не подтверждён. Ранее сохранён applying journal; повтор запрещён') from journal_error
                raise UninstallFailed('частичный откат; сохранён локальный recovery journal; повтор запрещён') from cause
            try:
                _save(_store(root), record)
            except (OSError, ValueError) as journal_error:
                raise UninstallFailed('файлы восстановлены, но восстановление записи не подтверждено; повтор запрещён') from journal_error
            if isinstance(cause, (KeyboardInterrupt, SystemExit)):
                raise
            raise UninstallFailed('применение прервано; собственные файлы восстановлены') from cause
        for relative in sorted(directories, key=lambda r: len(PurePosixPath(r).parts), reverse=True):
            if record['entries'][relative]['before'] is not None:
                continue
            parent, name = tree.location(relative)
            try:
                os.rmdir(name, dir_fd=parent)
            except OSError:
                # Owner files or runtime journals keep their containing directories.
                pass
    return current


def cli(argv, root, core):
    parser = argparse.ArgumentParser(prog='ai-ops uninstall', description='Сначала просмотрите план. Данные проекта сохраняются.')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--plan-sha256')
    parser.add_argument('--quiescent-window', action='store_true',
                        help='runtime остановлены, новые задачи не запускаются во время удаления')
    args = parser.parse_args(argv)
    if args.apply and not args.plan_sha256:
        print('Нужен показанный план: ./ai-ops uninstall, затем --apply --plan-sha256 HASH; ничего не изменено.')
        return 2
    if args.apply and not args.quiescent_window:
        print('Остановите runtime и новые задачи на время удаления; затем укажите --quiescent-window. Ничего не изменено.')
        return 2
    try:
        if not _supported():
            raise ValueError('безопасный учёт/удаление на этой платформе пока недоступны; ничего не изменено')
        from stack_profiles import install_lock
        with install_lock(Path(root)):
            result, _ = plan(root, core)
            for action in result['actions']:
                print(f"{action['action']}: {action['path']}")
            print('План SHA256: ' + result['sha256'])
            if args.apply:
                if args.plan_sha256 != result['sha256']:
                    raise ValueError('план изменился; повторите preview; ничего не изменено')
                from ai_ops_kit.lifecycle import session_migration_store
                with session_migration_store.barrier(Path(root), exclusive=True), _claim_locks(Path(root)):
                    apply(Path(root), core, args.plan_sha256)
                print('Подтверждённые файлы установки удалены/восстановлены. Данные проекта и локальная история сохранены.')
            else:
                print('Ничего не изменено. Остановите runtime/новые задачи. Применить: ./ai-ops uninstall --apply --quiescent-window --plan-sha256 ' + result['sha256'])
        return 0
    except UninstallFailed as exc:
        print(f'Применение не завершено: {exc}. Локальный журнал: {_store(root)}')
        return 1
    except BlockingIOError:
        print('Удаление занято другой операцией. Дождитесь её завершения и повторите preview; применение не начато.')
        return 2
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(f'Удаление остановлено: {exc}. Учёт неизвестен или изменён; ничего не принято. Проверьте установку и повторите preview.')
        return 2
