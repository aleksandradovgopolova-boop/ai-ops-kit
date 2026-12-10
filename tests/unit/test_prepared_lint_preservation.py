"""Сохранение lint-настроек: настоящая stock доставка и отказ несовместимых lifecycle hooks."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from ai_ops_kit.lifecycle import project_session as sessions
from test_prepared_session_update import stock_prepared as _stock_prepared, retained

KIT = Path(__file__).resolve().parents[2]


@pytest.fixture
def stock_prepared(tmp_path, monkeypatch, request):
    return _stock_prepared.__wrapped__(tmp_path, monkeypatch, request)


def load_setup():
    spec = importlib.util.spec_from_file_location('preserved_lint_setup', KIT / 'installer/lint_hook_setup.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('runtime', ['codex', 'claude-code'])
def test_preservation_keeps_actual_existing_optional_definition_bytes(tmp_path, runtime):
    setup = load_setup()
    relative = '.codex/hooks.json' if runtime == 'codex' else '.claude/settings.json'
    path = tmp_path / relative; path.parent.mkdir()
    original = b'{"hooks":{"PostToolUse":[{"hooks":[{"type":"command","command":"owner-only"}]}]},"owner":true}\n'
    path.write_bytes(original); path.chmod(0o600)
    assert setup.merge_settings(json.loads(original), True, group=setup.kit_group(runtime)) != json.loads(original)
    result = setup.ensure_lint_hook(tmp_path, runtime=runtime, preserve=True)
    assert result['action'] == 'preserved'
    assert path.read_bytes() == original and path.stat().st_mode & 0o777 == 0o600
    assert 'не применены' in setup.lint_hook_report_line(result)


def test_preservation_does_not_create_missing_settings_or_disable_default(tmp_path):
    setup = load_setup()
    result = setup.ensure_lint_hook(tmp_path, preserve=True)
    assert result['action'] == 'preserved' and not (tmp_path / '.claude').exists()
    assert setup.ensure_lint_hook(tmp_path)['action'] == 'created'
    assert json.loads((tmp_path / '.claude/settings.json').read_text())['hooks']['PostToolUse']


def test_preservation_flag_without_in_place_refuses_before_any_write(tmp_path):
    before = list(tmp_path.iterdir())
    result = subprocess.run([sys.executable, str(KIT / 'installer/ai_ops.py'), 'update', '--preserve-lint-hooks'],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30,
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    assert result.returncode == 2 and '--in-place' in result.stderr
    assert list(tmp_path.iterdir()) == before


@pytest.mark.slow
@pytest.mark.parametrize('stock_prepared', ['without-lint'], indirect=True)
def test_stock_prepared_update_delivers_managed_and_preserves_absent_optional_hooks(stock_prepared, tmp_path):
    from ai_ops_kit.lifecycle import session_prepared_update as update
    root, task, source, revision = stock_prepared
    before = retained(root, task)
    settings = {name: (root / name).read_bytes() for name in ('.codex/hooks.json', '.claude/settings.json')}
    assert all('PostToolUse' not in json.loads(raw)['hooks'] for raw in settings.values())
    policy_before = (root / '.ai/managed' / sessions.POLICY).read_bytes()
    snapshot = tmp_path / 'without-lint.json'
    captured = update.capture(root, 'codex', 'owner', snapshot)
    applied = update.apply(root, snapshot, captured['sha256'], source, revision)
    assert applied['phase'] == 'committed' and not applied['accepted'] and applied['models'] == 0
    assert (root / '.ai/managed' / sessions.POLICY).read_bytes() != policy_before
    assert (root / '.ai/managed' / sessions.POLICY).read_bytes() == (source / sessions.POLICY).read_bytes()
    assert all((root / name).read_bytes() == raw for name, raw in settings.items())
    saved = sessions.load(root, 'codex', 'owner')
    expected = dict(task, prepared_update=applied['id'],
                    next_step='Продолжи ту же подготовленную задачу; прежние проверки и reviews требуют нового подтверждения.')
    assert saved == expected
    after = retained(root, saved)
    assert all(after[key] == value for key, value in before.items() if key != 'task')
    report = json.loads((root / '.ai/runtime/last-update-report.json').read_text())
    assert report['status'] == 'ok'
    assert 'preserved' in json.dumps(report) and 'не применены' in json.dumps(report, ensure_ascii=False)
