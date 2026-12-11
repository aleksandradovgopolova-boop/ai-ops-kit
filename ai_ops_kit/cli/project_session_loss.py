"""Явное локальное прекращение утраченной задачи без приёмки и новая квалификация."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import yaml

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_loss as loss
from ai_ops_kit.lifecycle import session_loss_store as store
from ai_ops_kit.lifecycle import session_loss_intake


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('capture', 'apply', 'reconcile', 'intake', 'intake-reconcile', 'qualify', 'qualify-reconcile'))
    parser.add_argument('--project', required=True, type=Path, help='действующий checkout того же common Git')
    parser.add_argument('--old-root', type=Path)
    parser.add_argument('--runtime', choices=('codex', 'claude-code'))
    parser.add_argument('--session')
    parser.add_argument('--request')
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--snapshot-sha256')
    parser.add_argument('--after-loss', type=Path, help='точный committed receipt.json')
    parser.add_argument('--receipt-sha256')
    parser.add_argument('--quiescent-window', action='store_true')
    args = parser.parse_args(argv)
    try:
        store.require_posix()
        if args.action == 'capture':
            if None in (args.old_root, args.runtime, args.session, args.request, args.snapshot):
                raise ValueError('capture requires old-root/runtime/session/request/snapshot')
            captured = loss.capture(args.project, args.old_root, args.runtime, args.session, args.request,
                                    quiescent_window=args.quiescent_window)
            checksum = store.create(args.snapshot.absolute(), captured)
            result = {'status': 'captured', 'accepted': False, 'models': 0,
                      'snapshot': str(args.snapshot.absolute()), 'snapshot_sha256': checksum}
        elif args.action == 'apply':
            if args.snapshot is None or args.snapshot_sha256 is None:
                raise ValueError('apply requires exact snapshot and sha256')
            captured = store.document(args.snapshot, args.snapshot_sha256)
            result = loss.apply(args.project, captured, quiescent_window=args.quiescent_window)
        elif args.action == 'reconcile':
            result = loss.reconcile(args.project, args.request, quiescent_window=args.quiescent_window)
        else:
            if args.after_loss is None or args.receipt_sha256 is None:
                raise ValueError('new qualification requires explicit after-loss receipt and sha256')
            if args.action in ('qualify', 'qualify-reconcile'):
                if args.runtime is None or args.session is None:
                    raise ValueError('qualification requires runtime/session of allocated task')
                result = session_loss_intake.qualify(args.project, args.runtime, args.session,
                                                     args.after_loss, args.receipt_sha256,
                                                     quiescent_window=args.quiescent_window,
                                                     reconcile=args.action == 'qualify-reconcile')
            elif args.action == 'intake':
                raw = sys.stdin.buffer.read(262145)
                if len(raw) > 262144:
                    raise ValueError('payload exceeds 256 KiB')
                payload = json.loads(raw)
                if not isinstance(payload, dict) or set(payload) != {'prompt'}:
                    raise ValueError('intake requires exactly JSON object with prompt')
                task = session_loss_intake.intake(args.project, args.runtime, args.session, payload['prompt'],
                                                 args.after_loss, args.receipt_sha256,
                                                 quiescent_window=args.quiescent_window)
            else:
                task = session_loss_intake.reconcile(args.project, args.after_loss, args.receipt_sha256,
                                                    quiescent_window=args.quiescent_window)
            if args.action in ('intake', 'intake-reconcile'):
                result = {'status': 'new_qualification', 'accepted': False, 'models': 0,
                          'request_id': task['request_id'], 'loss_lineage': task['loss_lineage']}
        print(json.dumps(result, ensure_ascii=False))
        return 0  # administrative operation succeeded, never workflow acceptance
    except (OSError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError) as exc:
        print(json.dumps({'status': 'blocked', 'accepted': False, 'models': 0, 'reason': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
