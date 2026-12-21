"""Keep surviving local runtime history out of Git after uninstall."""
from __future__ import annotations

import base64
import os


_LOCAL_HISTORY_IGNORE = ('backups/', 'last-update-report.json', 'sessions/', 'setup/',
                         'active-work.yaml', '*.lock', '**/*.lock', '.gitignore')
_LOCAL_HISTORY_NAMES = {'backups', 'last-update-report.json', 'sessions', 'setup', 'active-work.yaml'}


def keep_ignored(tree):
    runtime = tree.read('.ai/runtime')
    if runtime is None:
        return None
    if runtime['kind'] != 'directory':
        raise ValueError('.ai/runtime: небезопасный тип; локальная история не спрятана')
    names = os.listdir(tree.directory('.ai/runtime'))
    if not any(name in _LOCAL_HISTORY_NAMES or name.endswith('.lock') for name in names):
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
    return relative, current
