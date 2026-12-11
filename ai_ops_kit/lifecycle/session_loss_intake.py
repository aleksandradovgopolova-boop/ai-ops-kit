"""Journalled explicit new canonical intake after a committed loss; no model calls."""
from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
import uuid

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_loss as loss
from ai_ops_kit.lifecycle import session_loss_store as store


def _lineage(receipt_path, checksum, old):
    return {'schema_version': 1, 'kind': 'new-qualification-after-loss', 'old_request': old['request'],
            'old_candidate': old['candidate'], 'receipt': str(receipt_path), 'receipt_sha256': checksum,
            'accepted': False}


def _operation(root, receipt_path, checksum, runtime, session):
    receipt = loss.validated(root, receipt_path, checksum)
    old = receipt['identity']
    if old['runtime'] != runtime or old['session'] != session or Path(old['old_root']) == Path(root):
        raise ValueError('new qualification requires same owner/session/runtime in a NEW valid checkout')
    return Path(receipt_path).parent, old


def _validate_intent(root, intent, receipt_path, checksum):
    task = intent['task']
    directory, old = _operation(root, receipt_path, checksum, task['runtime'], task['session_id'])
    expected_lineage = _lineage(receipt_path, checksum, old)
    if (intent.get('kind') != 'session-loss-intake-intent' or intent.get('schema_version') != 1
            or intent.get('root') != str(root) or task.get('status') != 'pending'
            or task.get('loss_lineage') != expected_lineage or task.get('request_id') == old['request']
            or task.get('input_origin') != {'kind': 'current-agent-intake', 'identity_scope': 'declared', 'hook_event_name': None}
            or not isinstance(task.get('prompt'), str) or not task['prompt'].strip()
            or len(task['prompt'].encode()) > 131072 or task.get('turn_id') is not None):
        raise ValueError('loss intake intent invalid/foreign')
    store.token(task['request_id'])
    # Loss authorizes no old gate reuse. Only a new canonical binding is possible.
    if task.get('binding') != sessions.binding(root, 'session-' + task['request_id']):
        raise ValueError('new intake source/config changed before commit')
    return directory, task


def _known_allocation(directory):
    # A committed operation must retain its original canonical journal. Temporary
    # bytes cannot silently restore a deleted committed intent.
    if os.path.lexists(Path(directory) / 'intake-commit.json'):
        return store.committed_intake_intent(directory)
    return store.known_intent(directory, 'intake-intent.json')


def _file_identity(info):
    return (info.st_dev, info.st_ino, info.st_nlink, info.st_mode, info.st_uid,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _known_temporary(path, expected):
    """Allow only allocated atomic-create bytes; preserve every temporary name."""
    for name, payload in expected.items():
        if not re.fullmatch(re.escape('.creating-' + name + '-') + '[0-9a-f]{32}', path.name):
            continue
        before = path.lstat()
        encoded = store.io.encoded(payload)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                or stat.S_IMODE(before.st_mode) != 0o600 or before.st_size != len(encoded)
                or before.st_nlink not in (1, 2)):
            raise ValueError('unsafe/conflicting allocated temporary state; preserved')
        if before.st_nlink == 2:
            # A post-link SIGKILL leaves exactly two names for the same inode.
            # Arbitrary hardlinks, including two temporary names, do not qualify.
            canonical = path.parent / name
            linked = canonical.lstat()
            if (not stat.S_ISREG(linked.st_mode) or (linked.st_dev, linked.st_ino) != (before.st_dev, before.st_ino)
                    or linked.st_nlink != 2):
                raise ValueError('allocated temporary has an unrelated hardlink; preserved')
            entry = store.io.read(canonical, atomic=True)
        else:
            entry = store.io.read(path)
        if (store.io.raw(entry) != encoded or entry['mode'] != 0o600
                or _file_identity(path.lstat()) != _file_identity(before)):
            raise ValueError('allocated temporary bytes/mode changed; preserved')
        return True
    return False


def _write_known(root, intent, receipt_path, checksum, *, reconcile):
    directory, task = _validate_intent(root, intent, receipt_path, checksum)
    session_dir = sessions.session_dir(root, task['runtime'], task['session_id'])
    expected = {task['request_id'] + '.json': task, 'active.json': {'request_id': task['request_id']}}
    # Reject unrelated task evidence; only the allocated task can be reconciled.
    for path in session_dir.glob('*'):
        if path.name not in (*expected, 'requests.lock', 'preparation.lock'):
            if not reconcile or not _known_temporary(path, expected):
                raise ValueError('new session contains unrelated state; preserved')
    for name, value in expected.items():
        path = session_dir / name
        if os.path.lexists(path):
            if not reconcile or store.document(path) != value:
                raise ValueError('new intake partial/conflicting state; explicit reconcile required')
    for name, value in expected.items():
        store.create_exact(session_dir / name, value) if reconcile else store.create(session_dir / name, value)
    store.create_exact(directory / 'intake-commit.json', store.intake_commit_marker(intent)) if reconcile else store.create(directory / 'intake-commit.json', store.intake_commit_marker(intent))
    return task


@sessions.session_migration_store.guarded
def intake(root, runtime, session, prompt, receipt_path, checksum, *, quiescent_window=False):
    if quiescent_window is not True:
        raise ValueError('new qualification requires explicit quiescent-window intent')
    if runtime != 'codex':
        raise ValueError('explicit canonical initial intake is supported for Codex only')
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 131072:
        raise ValueError('new prompt empty or exceeds 128 KiB')
    root = sessions.project_root(root)
    receipt_path = Path(receipt_path).absolute()
    directory, old = _operation(root, receipt_path, checksum, runtime, session)
    with store.locks(root, old, create_locks=True):
        if store.has_intake_evidence(directory):
            raise ValueError('loss already has known new intake; inspect/intake-reconcile, never allocate again')
        loss.validated(root, receipt_path, checksum)
        if sessions.load(root, runtime, session, missing_ok=True) is not None:
            raise ValueError('new checkout already has active task')
        # The canonical constructor is shared with normal begin; no synthetic old binding.
        task = sessions.new_task(root, runtime, session, prompt, None, uuid.uuid4().hex,
                                 after_loss={'receipt': str(receipt_path), 'sha256': checksum})
        if task['status'] != 'pending':
            raise ValueError('canonical new binding failed; no new intake was journalled')
        task['input_origin'] = {'kind': 'current-agent-intake', 'identity_scope': 'declared', 'hook_event_name': None}
        task['loss_lineage'] = _lineage(receipt_path, checksum, old)
        intent = {'kind': 'session-loss-intake-intent', 'schema_version': 1, 'root': str(root), 'task': task}
        store.create(directory / 'intake-intent.json', intent)  # allocated id+payload BEFORE any task writes
        return _write_known(root, intent, receipt_path, checksum, reconcile=False)


@sessions.session_migration_store.guarded
def reconcile(root, receipt_path, checksum, *, quiescent_window=False):
    if quiescent_window is not True:
        raise ValueError('intake reconcile requires explicit quiescent-window intent')
    receipt_path = Path(receipt_path).absolute()
    receipt = loss.validated(root, receipt_path, checksum)
    intent = _known_allocation(receipt_path.parent)
    task = intent['task']
    with store.locks(root, receipt['identity'], create_locks=True):
        marker = receipt_path.parent / 'intake-commit.json'
        if marker.exists():
            current = sessions.load(root, task['runtime'], task['session_id'])
            if current['request_id'] != task['request_id']:
                raise ValueError('new task replaced after committed intake')
            return current
        _validate_intent(root, intent, receipt_path, checksum)
        store.create_exact(receipt_path.parent / 'intake-intent.json', intent)
        return _write_known(root, intent, receipt_path, checksum, reconcile=True)


def validate_task(root, task, lineage):
    receipt_path = Path(lineage['receipt']).absolute()
    receipt = loss.validated(root, receipt_path, lineage['receipt_sha256'])
    if lineage != _lineage(receipt_path, lineage['receipt_sha256'], receipt['identity']):
        raise ValueError('task loss lineage changed')
    intent = store.document(receipt_path.parent / 'intake-intent.json')
    marker = store.document(receipt_path.parent / 'intake-commit.json')
    if (marker != store.intake_commit_marker(intent) or intent['root'] != str(Path(root).resolve())
            or any(task.get(key) != intent['task'].get(key) for key in ('request_id', 'runtime', 'session_id', 'prompt', 'loss_lineage', 'binding', 'input_origin', 'turn_id'))):
        raise ValueError('new loss intake uncommitted/tampered')


def _qualification_proof(root, task):
    """Only the accepted record and its evidence, never future source/refs/index."""
    paths = set((task.get('execution') or {}).get('files') or {})
    paths.update((task.get('execution') or {}).get('artifact_inputs') or {})
    record = sessions.session_dir(root, task['runtime'], task['session_id']) / (task['request_id'] + '.json')
    paths.add(record.relative_to(root).as_posix())
    if len(paths) > store.MAX_FILES:
        raise ValueError('qualification evidence exceeds bounded budget')
    proof, total = {}, 0
    for relative in sorted(paths):
        path = sessions.within(root, relative)
        if path.relative_to(root).as_posix() != relative:
            raise ValueError('qualification evidence path is not canonical')
        entry = store.fingerprint(path)
        if entry is None:
            raise ValueError('qualification evidence missing')
        total += entry['size']
        if total > store.MAX_TOTAL:
            raise ValueError('qualification evidence exceeds bounded budget')
        proof[relative] = entry
    return proof


def _qualification_matches(root, intent, known, task, receipt_path, checksum):
    expected = {'kind': 'session-loss-qualification-intent', 'schema_version': 1,
                'operation_id': store.token(intent['operation_id']), 'root': str(root),
                'runtime': task['runtime'], 'session_id': task['session_id'], 'request_id': task['request_id'],
                'intake_sha256': store.sha(known), 'loss_receipt_sha256': checksum,
                'evidence': _qualification_proof(root, task)}
    if intent != expected or Path(receipt_path).parent != store.common(root) / store.AREA / task['loss_lineage']['old_request']:
        raise ValueError('qualification seal does not match accepted allocation/evidence')
    sessions.review_verdict.recheck_model_completion(task, lambda path: sessions.within(root, path).read_bytes())
    if ((task.get('execution') or {}).get('mode') == 'current-session'
            and sessions.artifact_inputs(root, 'session-' + task['request_id']) != task['execution'].get('artifact_inputs')):
        raise ValueError('historical qualification artifact inventory changed')


def _qualified_task(root, known, receipt_path, checksum):
    original = known['task']
    if str(root) != known['root']:
        raise ValueError('qualification requires the allocated checkout')
    record = sessions.session_dir(root, original['runtime'], original['session_id']) / (original['request_id'] + '.json')
    task = store.document(record, canonical=False)
    pointer = store.document(record.parent / 'active.json', canonical=False)
    if pointer != {'request_id': original['request_id']}:
        raise ValueError('qualification requires current allocated task')
    validate_task(root, task, task['loss_lineage'])
    if task.get('status') != 'accepted' or sessions._verify(root, task['runtime'], task['session_id'], task=task).get('accepted') is not True:
        raise ValueError('canonical verification has not accepted the new qualification')
    return task


def _write_qualification(directory, intent, *, reconcile):
    expected = {'qualification-intent.json': intent,
                'qualification-receipt.json': store.qualification_receipt(intent),
                'qualification-commit.json': store.qualification_commit(intent)}
    # Validate every existing leaf/temporary before any reconcile write.
    for path in directory.iterdir():
        if not path.name.startswith(('qualification-', '.creating-qualification-')):
            continue
        if not reconcile:
            raise ValueError('known qualification operation; explicit qualify-reconcile required')
        if path.name in expected:
            if store.document(path) != expected[path.name] or store.io.read(path, atomic=True)['mode'] != 0o600:
                raise ValueError('conflicting qualification evidence; preserved')
        elif not _known_temporary(path, expected):
            raise ValueError('unknown qualification evidence; preserved')
    for name, value in expected.items():
        store.create_exact(directory / name, value) if reconcile else store.create(directory / name, value)
    store.committed_qualification_intent(directory)
    return {'status': 'verified_qualification', 'accepted': True, 'models': 0,
            'request_id': intent['request_id'], 'operation_id': intent['operation_id'],
            'qualification_receipt': str(directory / 'qualification-receipt.json'),
            'qualification_receipt_sha256': store.sha(expected['qualification-receipt.json'])}


@sessions.session_migration_store.guarded
def qualify(root, runtime, session, receipt_path, checksum, *, quiescent_window=False, reconcile=False):
    """Seal canonical acceptance of the NEW allocation; never executes a model/process."""
    if quiescent_window is not True:
        raise ValueError('qualification requires explicit quiescent-window intent')
    root = sessions.project_root(root)
    receipt_path = Path(receipt_path).absolute()
    directory, old = _operation(root, receipt_path, checksum, runtime, session)
    with store.locks(root, old, create_locks=True):
        known = store.committed_intake_intent(directory)
        if known['root'] != str(root):
            raise ValueError('qualification requires the allocated checkout')
        if known['task']['runtime'] != runtime or known['task']['session_id'] != session:
            raise ValueError('qualification runtime/session differs from allocated task')
        exists = store.has_qualification_evidence(directory)
        if exists and not reconcile:
            raise ValueError('known qualification operation; explicit qualify-reconcile required')
        # Reconcile knows exactly the existing operation ID. No allocation from missing state.
        intent = store.known_intent(directory, 'qualification-intent.json') if reconcile else None
        if reconcile and os.path.lexists(directory / 'qualification-commit.json'):
            sealed = store.committed_qualification_intent(directory)
            _require_accepted_allocation(directory, known, runtime, session)
            return _write_qualification(directory, sealed, reconcile=True)
        task = _qualified_task(root, known, receipt_path, checksum)
        if intent is None:
            intent = {'kind': 'session-loss-qualification-intent', 'schema_version': 1,
                      'operation_id': uuid.uuid4().hex, 'root': str(root), 'runtime': runtime,
                      'session_id': session, 'request_id': task['request_id'],
                      'intake_sha256': store.sha(known), 'loss_receipt_sha256': checksum,
                      'evidence': _qualification_proof(root, task)}
        _qualification_matches(root, intent, known, task, receipt_path, checksum)
        return _write_qualification(directory, intent, reconcile=reconcile)


def incomplete(root, runtime, session):
    """Deny pointerless partial intake too; canonical ordinary load stays fail-closed."""
    if not os.path.lexists(Path(root) / '.git'):
        return  # preserve ordinary missing-state diagnostics for an invalid old checkout
    area = store.common(root) / store.AREA
    if not area.exists() and not area.is_symlink():
        return
    for directory in area.iterdir():
        if store.has_intake_evidence(directory):
            intent = _known_allocation(directory)
            task = intent['task']
            if (intent['root'] == str(Path(root).resolve()) and task['runtime'] == runtime
                    and task['session_id'] == session):
                if not (directory / 'intake-commit.json').exists():
                    raise ValueError('incomplete loss intake; explicit intake-reconcile required')
                if store.has_qualification_evidence(directory):
                    store.committed_qualification_intent(directory)


def _require_accepted_allocation(directory, known, runtime, session):
    original = known['task']
    record = sessions.session_dir(known['root'], runtime, session) / (original['request_id'] + '.json')
    saved = store.document(record, canonical=False)
    immutable = ('request_id', 'runtime', 'session_id', 'prompt', 'binding', 'input_origin', 'loss_lineage', 'turn_id')
    if (saved.get('status') != 'accepted' or any(saved.get(key) != original.get(key) for key in immutable)):
        raise ValueError('continue the known loss requalification; no replacement request')
    intent = store.committed_qualification_intent(directory)
    lineage = saved['loss_lineage']
    _qualification_matches(Path(known['root']), intent, known, saved, lineage['receipt'], lineage['receipt_sha256'])


def validate_stored_task(root, task):
    lineage = task.get('loss_lineage')
    if lineage is not None:
        validate_task(root, task, lineage)
        directory = Path(lineage['receipt']).parent
        if store.has_qualification_evidence(directory):
            _require_accepted_allocation(directory, store.committed_intake_intent(directory), task['runtime'], task['session_id'])
        return
    area = store.common(root) / store.AREA
    if not area.exists() and not area.is_symlink():
        return
    for directory in area.iterdir():
        operation = store.known_intent(directory, 'intent.json')
        old = operation['capture']['frozen']['identity']
        if old['runtime'] != task['runtime'] or old['session'] != task['session_id']:
            continue
        receipt = loss._receipt(operation)
        loss.validated(root, directory / 'receipt.json', store.sha(receipt))
        if not store.has_intake_evidence(directory):
            raise ValueError('loss allocation is unknown; ordinary task refused')
        known = store.committed_intake_intent(directory)
        if known['task']['request_id'] == task['request_id']:
            raise ValueError('allocated loss intake is missing its lineage')
        _require_accepted_allocation(directory, known, task['runtime'], task['session_id'])


def allow_new_request(root, runtime, session, after_loss):
    """A missing old pointer cannot be bypassed by ordinary begin in another worktree."""
    area = store.common(root) / store.AREA
    if not area.exists() and not area.is_symlink():
        if after_loss is not None:
            raise ValueError('after-loss requires canonical committed loss')
        return
    for directory in area.iterdir():
        intent = store.known_intent(directory, 'intent.json')
        old = intent['capture']['frozen']['identity']
        if old['runtime'] != runtime or old['session'] != session:
            continue
        receipt = loss._receipt(intent)
        path = directory / 'receipt.json'
        checksum = store.sha(receipt)
        loss.validated(root, path, checksum)
        if store.has_intake_evidence(directory):
            known = store.committed_intake_intent(directory)
            _require_accepted_allocation(directory, known, runtime, session)
        elif after_loss != {'receipt': str(path), 'sha256': checksum}:
            raise ValueError('explicit after-loss receipt required before new qualification')
