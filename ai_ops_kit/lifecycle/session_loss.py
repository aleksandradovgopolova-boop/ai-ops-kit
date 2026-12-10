"""Explicit lost-not-accepted disposition, immutable journal and coordination projection."""
from __future__ import annotations

from pathlib import Path

from ai_ops_kit.lifecycle import session_loss_store as store


def capture(repository, old_root, runtime, session, request, *, quiescent_window=False):
    if quiescent_window is not True:
        raise ValueError('loss capture requires explicit quiescent-window intent, not approval/acceptance')
    identity = store.old_identity(repository, old_root, runtime, session, request)
    with store.locks(repository, identity, create_locks=False):
        frozen = store.frozen_inputs(repository, identity)
        if store.old_identity(repository, old_root, runtime, session, request) != identity:
            raise ValueError('old identity changed during capture')
    return {'schema_version': 1, 'kind': 'session-loss-capture', 'accepted': False, 'models': 0,
            'quiescent_window': True, 'frozen': frozen}


def operation(repository, request):
    return store.common(repository) / store.AREA / store.token(request)


def validate_capture(value):
    if (not isinstance(value, dict) or value.get('schema_version') != 1
            or value.get('kind') != 'session-loss-capture' or value.get('accepted') is not False
            or value.get('models') != 0 or value.get('quiescent_window') is not True):
        raise ValueError('invalid loss capture')
    identity = value['frozen']['identity']
    store.token(identity['request'])
    return identity


def _cas(repository, capture_value):
    identity = validate_capture(capture_value)
    current = store.old_identity(repository, identity['old_root'], identity['runtime'], identity['session'], identity['request'])
    now = store.frozen_inputs(repository, current)
    if now != capture_value['frozen']:
        raise ValueError('loss CAS conflict; no disposition was committed')
    return identity


def _intent(captured):
    return {'schema_version': 1, 'kind': 'session-loss-intent', 'capture': captured,
            'capture_sha256': store.sha(captured), 'accepted': False, 'models': 0}


def _receipt(intent):
    return {'schema_version': 1, 'kind': 'session-loss-receipt', 'status': 'lost_not_accepted',
            'accepted': False, 'models': 0, 'intent_sha256': store.sha(intent),
            'identity': intent['capture']['frozen']['identity']}


def _commit(intent, receipt):
    return {'schema_version': 1, 'kind': 'session-loss-commit', 'intent_sha256': store.sha(intent),
            'receipt_sha256': store.sha(receipt), 'status': 'lost_not_accepted', 'accepted': False, 'models': 0}


def apply(repository, capture_value, *, quiescent_window=False):
    if quiescent_window is not True:
        raise ValueError('loss apply requires new explicit quiescent-window intent')
    identity = validate_capture(capture_value)
    directory = operation(repository, identity['request'])
    if directory.exists():
        raise ValueError('known loss operation exists; inspect/reconcile, never repeat apply')
    with store.locks(repository, identity, create_locks=True):
        _cas(repository, capture_value)
        intent = _intent(capture_value)
        store.create(directory / 'intent.json', intent)  # immutable full intent BEFORE receipt
        receipt = _receipt(intent)
        store.create(directory / 'receipt.json', receipt)
        store.create(directory / 'commit.json', _commit(intent, receipt))  # commit LAST
    return {'status': 'lost_not_accepted', 'accepted': False, 'models': 0,
            'receipt': str(directory / 'receipt.json'), 'receipt_sha256': store.sha(receipt)}


def reconcile(repository, request, *, quiescent_window=False):
    """Only finish the known immutable operation; never recapture or allocate identity."""
    if quiescent_window is not True:
        raise ValueError('loss reconcile requires explicit quiescent-window intent')
    directory = operation(repository, request)
    intent = store.known_intent(directory, 'intent.json')
    captured = intent['capture']
    if intent != _intent(captured):
        raise ValueError('loss intent invalid')
    identity = validate_capture(captured)
    if identity['request'] != request:
        raise ValueError('loss request mismatch')
    with store.locks(repository, identity, create_locks=True):
        # A committed operation has a narrower ongoing contract, allowing new work.
        if (directory / 'commit.json').exists():
            receipt = validated(repository, directory / 'receipt.json', store.sha(_receipt(intent)))
        else:
            _cas(repository, captured)
            store.create_exact(directory / 'intent.json', intent)
            receipt = _receipt(intent)
            store.create_exact(directory / 'receipt.json', receipt)
            store.create_exact(directory / 'commit.json', _commit(intent, receipt))
    return {'status': 'lost_not_accepted', 'accepted': False, 'models': 0,
            'receipt': str(directory / 'receipt.json'), 'receipt_sha256': store.sha(receipt)}


def validated(repository, receipt_path, receipt_sha256):
    """Ongoing old-state checks do NOT freeze new refs/registry rows/root index."""
    receipt_path = Path(receipt_path).absolute()
    receipt = store.document(receipt_path, receipt_sha256)
    identity = receipt['identity']
    directory = operation(repository, identity['request'])
    if receipt_path != directory / 'receipt.json':
        raise ValueError('loss receipt is outside canonical common store')
    intent = store.document(directory / 'intent.json')
    if intent != _intent(intent['capture']) or receipt != _receipt(intent):
        raise ValueError('loss receipt/intent mismatch')
    marker = store.document(directory / 'commit.json')
    if marker != _commit(intent, receipt):
        raise ValueError('loss operation is incomplete or commit changed')
    old = intent['capture']['frozen']
    current_identity = store.old_identity(repository, identity['old_root'], identity['runtime'],
                                          identity['session'], identity['request'], check_dead=False)
    if current_identity != identity:
        raise ValueError('committed old identity changed')
    current = store.frozen_inputs(repository, identity, include_target=False)
    for key in ('admin', 'source', 'owner', 'runtime', 'artifacts'):
        if current[key] != old[key]:
            raise ValueError('committed old source/runtime/admin changed: ' + key)
    return receipt


def projection(repository, entries):
    """Derived only; raw claims never change. Pending journals block coordination."""
    if repository is None:
        return entries
    common = store.common(repository)
    area = common / store.AREA
    if not area.exists() and not area.is_symlink():
        return entries  # no POSIX-only administrative IO on ordinary Windows path
    store.require_posix()
    store.owned_directory(area)
    result = list(entries)
    for directory in sorted(area.iterdir()):
        store.token(directory.name)
        store.owned_directory(directory)
        intent = store.document(directory / 'intent.json')
        receipt = _receipt(intent)
        validated(repository, directory / 'receipt.json', store.sha(receipt))
        identity = receipt['identity']
        # A missing new-intake commit must not be silently ignored by register.
        if (directory / 'intake-intent.json').exists() or list(directory.glob('.creating-intake-intent.json-*')):
            from ai_ops_kit.lifecycle import session_loss_intake
            session_loss_intake.committed_intent(directory)
        result = [dict(entry, status='superseded', status_reason='lost_not_accepted',
                       _loss_disposition={'receipt': str(directory / 'receipt.json'), 'sha256': store.sha(receipt)})
                  if (entry.get('id') == 'session-' + identity['request']
                      and entry.get('machine') == identity['machine']) else entry for entry in result]
    return result


def guard_task(root, task):
    """Normal load/verify cannot accept an uncommitted or tampered lineage task."""
    from ai_ops_kit.lifecycle import session_loss_intake
    session_loss_intake.validate_stored_task(root, task)
