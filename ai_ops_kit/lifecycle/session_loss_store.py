"""Bounded local loss evidence; never fabricates original task or acceptance."""
from __future__ import annotations

import contextlib
import json
import os
import re
import socket
import stat
from pathlib import Path

import yaml

from ai_ops_kit.shared import gitio
from ai_ops_kit.lifecycle import session_migration_store as io

AREA = 'ai-ops/session-loss'
MAX_FILES = 100000
MAX_FILE = 32 * 1024 * 1024
MAX_TOTAL = 512 * 1024 * 1024


def require_posix():
    if os.name != 'posix':
        raise ValueError('administrative loss recovery requires POSIX; ordinary lifecycle is unchanged')


def token(value, size=32):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{' + str(size) + '}', value):
        raise ValueError('invalid loss identity/digest')
    return value


def sha(value):
    return io.sha(io.encoded(value))


def git(root, *args):
    result = gitio.raw_group(['-C', str(root), *args], timeout=10)
    if result.returncode:
        raise ValueError('loss Git identity cannot be measured: ' + result.stderr[:200])
    return result.stdout.rstrip('\n')


def common(root):
    root = Path(root).absolute()
    measured = Path(git(root, 'rev-parse', '--git-common-dir'))
    result = (root / measured).resolve() if not measured.is_absolute() else measured.resolve()
    return result


def owned_directory(path):
    # read() additionally pins all parent components when reading files.
    path = Path(path).absolute()
    with io.parent(path / '.identity'):
        info = path.stat(follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError('loss directory has foreign owner/type')
    return path


def fingerprint(path):
    path = Path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        # A missing leaf must not hide a substituted symlink parent.
        ancestor = path.parent
        while not ancestor.exists() and not ancestor.is_symlink():
            ancestor = ancestor.parent
        with io.parent(ancestor / '.identity'):
            pass
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_size > MAX_FILE:
        raise ValueError('loss evidence requires bounded owned files without links')
    entry = io.read(path)
    return {'sha256': io.sha(io.raw(entry)), 'mode': entry['mode'], 'size': info.st_size}


def inventory(root, prefixes, *, exclude=(), record_absent=True):
    """Hash-only bounded inventory; no secrets or source payload are copied."""
    root = Path(root)
    result, total = {}, 0
    for prefix in prefixes:
        base = root / prefix
        if not base.exists() and not base.is_symlink():
            if record_absent:
                result[str(prefix)] = None
            continue
        paths = [base]
        if base.is_dir() and not base.is_symlink():
            paths = []
            for directory, dirs, names in os.walk(base, followlinks=False):
                dirs[:] = sorted(name for name in dirs if name not in ('__pycache__', 'node_modules'))
                for name in dirs:
                    owned_directory(Path(directory) / name)
                paths.extend(Path(directory) / name for name in sorted(names))
        for path in paths:
            relative = path.relative_to(root).as_posix()
            if relative in exclude or path.name.endswith('.lock') or path.suffix == '.pyc':
                continue
            value = fingerprint(path)
            total += value['size'] if value else 0
            if len(result) >= MAX_FILES or total > MAX_TOTAL:
                raise ValueError('loss inventory exceeds bounded budget')
            result[relative] = value
    return dict(sorted(result.items()))


def document(path, expected=None, *, canonical=True):
    info = Path(path).lstat()
    if info.st_uid != os.getuid():
        raise ValueError('loss evidence has foreign owner')
    raw = io.raw(io.read(path, atomic=True))
    if expected is not None and io.sha(raw) != token(expected, 64):
        raise ValueError('loss evidence digest mismatch')
    value = json.loads(raw)
    if canonical and raw != io.encoded(value):
        raise ValueError('immutable loss evidence bytes changed')
    return value


def create(path, value):
    return io.create(path, value)


def create_exact(path, value):
    """Only explicit reconcile calls this idempotent primitive."""
    try:
        create(path, value)
    except FileExistsError:
        if document(path) != value:
            raise ValueError('loss journal conflicts; preserved existing evidence') from None


def absent_records(root, runtime, session, request):
    directory = Path(root) / '.ai/runtime/sessions' / ('project-' + io.sha((runtime + ':' + session).encode())[:32])
    for name in ('active.json', request + '.json'):
        if fingerprint(directory / name) is not None:
            raise ValueError('old task/pointer exists or reappeared; loss recovery refused')
    return directory


def dead(pid):
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise ValueError('old owner PID unknown')
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    except (PermissionError, OSError) as exc:
        raise ValueError('old owner PID liveness unknown') from exc
    raise ValueError('old owner PID is live')


def old_identity(repository, old_root, runtime, session, request, *, check_dead=True):
    require_posix()
    token(request)
    if runtime not in ('codex', 'claude-code') or not isinstance(session, str) or not session or len(session) > 1024:
        raise ValueError('invalid old runtime/session')
    repo = owned_directory(common(repository))
    old_root = owned_directory(old_root)
    if os.path.lexists(old_root / '.git'):
        raise ValueError('old .git still exists; not bounded orphan loss')
    matches = []
    for admin in (repo / 'worktrees').iterdir():
        owned_directory(admin)
        if io.raw(io.read(admin / 'gitdir')).decode().rstrip('\n') == str(old_root / '.git'):
            matches.append(admin)
    if len(matches) != 1:
        raise ValueError('orphan worktree admin identity is not unique')
    admin = matches[0]
    if (admin / 'locked').exists() or (admin / 'index.lock').exists():
        raise ValueError('orphan worktree locked/busy')
    index = fingerprint(admin / 'index')
    if index is None:
        raise ValueError('retained old index is required for loss recovery')
    if (admin / io.raw(io.read(admin / 'commondir')).decode().strip()).resolve() != repo:
        raise ValueError('worktree common repository mismatch')
    branch_line = io.raw(io.read(admin / 'HEAD')).decode().strip()
    if not branch_line.startswith('ref: refs/heads/'):
        raise ValueError('loss requires frozen named old branch')
    branch = branch_line[5:]
    candidate = git(repository, 'rev-parse', '--verify', branch + '^{commit}')
    token(candidate, 40)
    registry = yaml.safe_load(io.raw(io.read(repo / 'ai-ops/active-work.yaml')))
    wid = 'session-' + request
    rows = [row for row in registry.get('active', []) if row.get('id') == wid]
    if len(rows) != 1:
        raise ValueError('old registry row is not unique')
    row = rows[0]
    machine = socket.gethostname()
    if (row.get('owner_session') != session or row.get('machine') != machine
            or row.get('branch') not in (branch, branch.removeprefix('refs/heads/'))
            or row.get('worktree') != str(old_root) or row.get('status') not in ('in-progress', 'blocked', 'paused')):
        raise ValueError('old claim owner/session/machine/worktree mismatch')
    if check_dead:
        dead(row.get('owner_pid'))
    claims = []
    for path in (repo / 'ai-ops/claims').glob('*.yaml'):
        rec = yaml.safe_load(io.raw(io.read(path)))
        if rec.get('id') == wid:
            claims.append((path, rec))
    if len(claims) != 1:
        raise ValueError('old copy claim is not unique')
    path, rec = claims[0]
    if any(rec.get(key) != row.get(key) for key in ('id', 'branch', 'machine', 'owner_session', 'worktree', 'controller_attempt')):
        raise ValueError('old copy claim differs from registry')
    absent_records(old_root, runtime, session, request)
    return {'common': str(repo), 'old_root': str(old_root), 'admin': str(admin), 'runtime': runtime,
            'session': session, 'request': request, 'uid': os.getuid(), 'machine': machine,
            'runtime_basis': 'operator-declared-from-owner-evidence',
            'branch': branch, 'candidate': candidate, 'old_row': row,
            'copy_path': path.relative_to(repo).as_posix(), 'copy': fingerprint(path),
            'index': index, 'head': fingerprint(admin / 'HEAD')}


def source_inventory(root, arguments):
    result = gitio.raw_group(arguments, timeout=10, binary=True)
    if result.returncode:
        raise ValueError('source inventory unavailable')
    names = sorted(set(os.fsdecode(name) for name in result.stdout.split(b'\0') if name))
    source, total = {}, 0
    for name in names:
        if 'node_modules' in Path(name).parts or '__pycache__' in Path(name).parts or name.endswith('.pyc'):
            continue  # generated dependencies are not original source/provenance
        if Path(name).is_absolute() or '..' in Path(name).parts or name.startswith('.ai/runtime/'):
            if name.startswith('.ai/runtime/'):
                continue
            raise ValueError('unsafe source path')
        value = fingerprint(Path(root) / name)
        source[name] = value
        total += value['size'] if value else 0
        if len(source) > MAX_FILES or total > MAX_TOTAL:
            raise ValueError('source inventory exceeds bounded budget')
    return source


def target_inputs(repository):
    root = owned_directory(git(repository, 'rev-parse', '--show-toplevel'))
    admin = Path(git(root, 'rev-parse', '--absolute-git-dir'))
    return {'root': str(root), 'head': git(root, 'rev-parse', 'HEAD'),
            'branch': git(root, 'symbolic-ref', 'HEAD'), 'index': fingerprint(admin / 'index'),
            'source': source_inventory(root, ['-C', str(root), 'ls-files', '-z', '--cached', '--others', '--exclude-standard']),
            'owner': inventory(root, ['.ai-ops.yaml', '.ai/managed', 'AGENTS.md', 'CLAUDE.md', '.codex', '.claude'])}


def frozen_inputs(repository, identity, *, include_target=True):
    repo, old = Path(identity['common']), Path(identity['old_root'])
    admin = Path(identity['admin'])
    # The old footprint can be mostly absent. Missing tracked paths stay unknown.
    source = source_inventory(old, ['--git-dir=' + str(admin), '--work-tree=' + str(old),
                                   'ls-files', '-z', '--cached', '--others', '--exclude-standard'])
    return {'identity': identity, 'target': target_inputs(repository) if include_target else None,
            'refs': git(repository, 'show-ref') if include_target else None,
            'common': inventory(repo, ['config', 'packed-refs', 'refs', 'ai-ops/claims', 'ai-ops/active-work.yaml']) if include_target else None,
            'admin': inventory(admin, ['.']), 'source': source,
            'owner': inventory(old, ['.ai-ops.yaml', '.ai/managed', 'AGENTS.md', 'CLAUDE.md', '.codex', '.claude']),
            'runtime': inventory(old, ['.ai/runtime'], record_absent=False),
            'artifacts': inventory(old, ['features/session-' + identity['request'], '.ai/runplan', 'openspec/changes'])}


@contextlib.contextmanager
def locks(repository, identity, *, create_locks):
    """Same canonical registry lock, plus old request/preparation locks. Never wait."""
    require_posix()
    import fcntl
    paths = [Path(identity['common']) / 'ai-ops/active-work.yaml.lock',
             Path(identity['admin']) / 'index.lock']
    directory = absent_records(identity['old_root'], identity['runtime'], identity['session'], identity['request'])
    target = Path(git(repository, 'rev-parse', '--show-toplevel'))
    io.incomplete(target)
    current = target / '.ai/runtime/sessions' / directory.name
    target_barrier = target / '.ai/runtime/sessions/.migrations/writer.lock'
    paths += [directory / 'requests.lock', directory / 'preparation.lock',
              Path(identity['old_root']) / '.ai/runtime/sessions/.migrations/writer.lock',
              current / 'requests.lock', current / 'preparation.lock', target_barrier]
    with contextlib.ExitStack() as held:
        for path in paths:
            # index.lock is a Git exclusive-create marker, not a flock file.
            if path.name == 'index.lock':
                if path.exists() or path.is_symlink():
                    raise ValueError('Git writer is busy')
                continue
            try:
                context = io.parent(path, create=create_locks)
                parent, name = held.enter_context(context)
                fd = os.open(name, os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT if create_locks else 0), 0o600, dir_fd=parent)
            except FileNotFoundError:
                if create_locks:
                    raise
                continue
            held.callback(os.close, fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                raise ValueError('unsafe loss lock')
            try:
                mode = fcntl.LOCK_SH if path == target_barrier else fcntl.LOCK_EX
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('lifecycle writer busy; loss recovery refused') from None
        # Other common linked worktrees may have an active Git writer.
        if list(Path(identity['common']).glob('**/index.lock')):
            raise ValueError('common repository Git writer busy')
        io.incomplete(target)
        yield


def known_intent(directory, name):
    """Read an allocated durable intent, including SIGKILL before its atomic link."""
    path = Path(directory) / name
    if os.path.lexists(path):
        return document(path)
    temporary = sorted(Path(directory).glob('.creating-' + name + '-*'))
    if len(temporary) != 1:
        raise ValueError('no unique known durable intent; inspect preserved operation')
    return document(temporary[0])


def intake_commit_marker(intent):
    return {'kind': 'session-loss-intake-commit', 'schema_version': 1,
            'intent_sha256': sha(intent), 'request_id': intent['task']['request_id'],
            'accepted': False, 'models': 0}


def has_intake_evidence(directory):
    directory = Path(directory)
    return (any(os.path.lexists(directory / name) for name in ('intake-intent.json', 'intake-commit.json'))
            or any(directory.glob('.creating-intake-intent.json-*'))
            or any(directory.glob('.creating-intake-commit.json-*'))
            or has_qualification_evidence(directory))


def committed_intake_intent(directory):
    intent = document(Path(directory) / 'intake-intent.json')
    marker = document(Path(directory) / 'intake-commit.json')
    if marker != intake_commit_marker(intent):
        raise ValueError('partial/tampered loss intake; explicit intake-reconcile required')
    return intent


def has_qualification_evidence(directory):
    return any(path.name.startswith(('qualification-', '.creating-qualification-'))
               for path in Path(directory).iterdir())


def qualification_receipt(intent):
    return {'kind': 'session-loss-qualification-receipt', 'schema_version': 1,
            'intent_sha256': sha(intent), 'operation_id': intent['operation_id'],
            'request_id': intent['request_id'], 'accepted': True}


def qualification_commit(intent):
    return {'kind': 'session-loss-qualification-commit', 'schema_version': 1,
            'intent_sha256': sha(intent), 'receipt_sha256': sha(qualification_receipt(intent)),
            'operation_id': intent['operation_id'], 'request_id': intent['request_id']}


def committed_qualification_intent(directory):
    """Pure read boundary: a partial seal cannot authorize ordinary work."""
    directory = Path(directory)
    if not all(os.path.lexists(directory / ('qualification-' + name + '.json'))
               for name in ('intent', 'receipt', 'commit')):
        raise ValueError('missing/partial qualification seal; explicit qualify-reconcile required')
    intent = document(directory / 'qualification-intent.json')
    token(intent['operation_id'])
    token(intent['request_id'])
    if (intent.get('kind') != 'session-loss-qualification-intent' or intent.get('schema_version') != 1
            or document(directory / 'qualification-receipt.json') != qualification_receipt(intent)
            or document(directory / 'qualification-commit.json') != qualification_commit(intent)):
        raise ValueError('partial/tampered qualification seal; explicit qualify-reconcile required')
    expected = {'qualification-intent.json', 'qualification-receipt.json', 'qualification-commit.json'}
    for path in directory.iterdir():
        if path.name.startswith(('qualification-', '.creating-qualification-')):
            # SIGKILL after link may retain exactly the private atomic twin.
            canonical = path if path.name in expected else next(
                (directory / name for name in expected
                 if re.fullmatch(re.escape('.creating-' + name + '-') + '[0-9a-f]{32}', path.name)), None)
            if canonical is None:
                raise ValueError('unknown qualification evidence; preserved')
            entry = io.read(canonical, atomic=True)
            if entry['mode'] != 0o600 or io.raw(entry) != io.encoded(document(canonical)):
                raise ValueError('qualification evidence bytes/mode changed')
            if path != canonical:
                info, leaf = path.lstat(), canonical.lstat()
                twin = (info.st_dev, info.st_ino) == (leaf.st_dev, leaf.st_ino)
                temporary = entry if twin else io.read(path)
                if info.st_uid != os.getuid() or temporary != entry:
                    raise ValueError('conflicting qualification temporary; preserved')
    return intent
