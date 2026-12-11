"""Диагностика не меняет решение проверки и не переносит произвольный вывод."""
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit
KIT = Path(__file__).resolve().parents[2]


def document(findings):
    return {'kind': 'ai-ops-child-diagnostics', 'schema_version': 1, 'findings': findings}


def run_fixture(tmp_path, monkeypatch, payload, stderr='', rc=7):
    from installer import managed_state, core
    validators = tmp_path / 'validators'
    validators.mkdir()
    managed = tmp_path / 'managed'
    managed.mkdir()
    sentinel = managed / 'unchanged'
    sentinel.write_bytes(b'original managed bytes')
    script = validators / 'validate_ai_ops_child.py'
    script.write_text('import os,sys\nfrom pathlib import Path\n'
                      f'Path({str(tmp_path / "calls")!r}).open("a").write("1")\n'
                      f'Path({str(tmp_path / "env")!r}).write_text(os.getenv("AI_OPS_CHILD_DIAGNOSTICS", "absent"))\n'
                      f'sys.stdout.write({payload!r}); sys.stderr.write({stderr!r}); sys.exit({rc})\n')
    monkeypatch.setattr(managed_state, '_ao', lambda: SimpleNamespace(CI=validators, MANAGED=managed))
    monkeypatch.setattr(managed_state, '_core', lambda: core)
    result = managed_state.run_validators([['validate_ai_ops_child.py']])
    assert (tmp_path / 'calls').read_text() == '1'
    assert (tmp_path / 'env').read_text() == '1'
    assert sentinel.read_bytes() == b'original managed bytes'
    return result


def test_actual_subprocess_reason_is_preserved_without_changing_exit(tmp_path, monkeypatch):
    result = run_fixture(tmp_path, monkeypatch, json.dumps(document([{'code': 'managed_release_mismatch', 'count': 9}])))
    assert result[0]['status'] == 'fail' and result[0]['returncode'] == 7
    assert result[0]['diagnostics'] == [{'code': 'managed_release_mismatch', 'count': 9}]
    from installer.validation_output import render
    text = render(result)
    assert '9' in text and 'Среди причин' in text and './ai-ops validate' in text
    assert 'код выхода: 7' in text


@pytest.mark.parametrize('payload', [
    'legacy arbitrary-secret', '{broken', 'x' * 4097,
    '{"kind":"bad","kind":"ai-ops-child-diagnostics","schema_version":1,"findings":[]}',
    json.dumps(dict(document([]), unexpected='short-secret')),
    json.dumps(document([{'code': 'unknown', 'count': 1}])),
    json.dumps(document([{'code': 'managed_release_mismatch', 'count': True}])),
    json.dumps(document([{'code': 'managed_release_mismatch', 'count': -1}])),
    json.dumps(document([])),
    json.dumps(dict(document([]), schema_version=True)),
    json.dumps(document([{'code': 'child_validation_failed', 'extra': 'secret'}])),
])
def test_legacy_or_invalid_output_is_withheld_not_accepted(tmp_path, monkeypatch, payload):
    result = run_fixture(tmp_path, monkeypatch, payload)
    assert result[0]['status'] == 'fail' and result[0]['returncode'] == 7
    assert result[0]['diagnostics_status'] == 'unavailable'
    assert 'diagnostics' not in result[0]
    assert payload not in json.dumps(result)


def test_stderr_and_unknown_fields_cannot_leak_to_console_or_report(tmp_path, monkeypatch, capsys):
    from installer import asset_ops, managed_state
    secret = secrets.token_urlsafe(24)
    raw = secret + '\nhttps://user:password@private.invalid\nAuthorization: abc\n::warning::oops\x1b[31m/private/secret'
    result = run_fixture(tmp_path, monkeypatch, json.dumps(document([{'code': 'child_validation_failed'}])), stderr=raw)
    monkeypatch.setattr(asset_ops, '_core', lambda: SimpleNamespace(run_validators=lambda _: result))
    monkeypatch.setattr(asset_ops, '_validate_pre_pr', lambda _: 0)
    assert asset_ops.cmd_validate() == 1
    text = capsys.readouterr().out
    assert 'сырой вывод скрыт' in text
    assert secret not in text + json.dumps({'smoke_tests': result})
    assert 'private.invalid' not in text + json.dumps(result)
    assert '\x1b' not in text + json.dumps(result)
    monkeypatch.setattr(managed_state, '_ao', lambda: SimpleNamespace(REPO_ROOT=tmp_path, AI_DIR=tmp_path / '.ai'))
    report = managed_state.write_report({'smoke_tests': result})
    saved = report.read_text()
    assert secret not in saved and 'private.invalid' not in saved and '::warning::' not in saved
    assert json.loads(saved)['smoke_tests'][0]['returncode'] == 7


def test_other_validator_does_not_inherit_protocol_flag(tmp_path, monkeypatch):
    from installer import managed_state, core
    monkeypatch.setattr(managed_state, '_core', lambda: core)
    script = tmp_path / 'other.py'
    script.write_text('import os; assert "AI_OPS_CHILD_DIAGNOSTICS" not in os.environ\n')
    monkeypatch.setenv('AI_OPS_CHILD_DIAGNOSTICS', '1')
    monkeypatch.setattr(managed_state, '_ao', lambda: SimpleNamespace(CI=tmp_path, MANAGED=tmp_path))
    result = managed_state.run_validators([['other.py']])
    assert result == [{'check': 'other.py', 'status': 'pass', 'returncode': 0}]


def test_real_child_validator_emits_count_only_and_preserves_product_bytes(tmp_path):
    version = (KIT / 'VERSION').read_text().strip()
    (tmp_path / '.ai-ops.yaml').write_text('kind: ai-ops-child-config\nparent: {installed_version: ' + version + '}\npresets: {}\nadapters: {}\nproviders: {configured: [{id: fake, credentials_ref: short-secret-XYZ}]}\n')
    for zone in ('managed', 'project', 'custom', 'runtime', 'generated'):
        (tmp_path / '.ai' / zone).mkdir(parents=True)
    managed = tmp_path / '.ai/managed'
    (managed / '.checksums.json').write_text('{}')
    (managed / '.provenance.json').write_text(json.dumps({'installed_version': version}))
    (managed / 'manifest').mkdir()
    (managed / 'manifest/ai-ops-manifest.yaml').write_text('ai_ops: {package_version: ' + version + '}\n')
    before = {str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    code = ('import runpy,sys,types\n'
            'sys.modules["ai_managed_checksums"] = types.SimpleNamespace(verify=lambda _:0, release_drift=lambda *a:["short-secret-XYZ"]*9)\n'
            f'ns=runpy.run_path({str(KIT / "ai_ops_kit/validation/validate_ai_ops_child.py")!r})\n'
            'sys.exit(ns["entry"]())\n')
    # Реальный managed-first контекст: старая копия не содержит нового helper.
    stale = tmp_path / '.ai/managed/ai_ops_kit'
    stale.mkdir()
    (stale / '__init__.py').write_text('')
    (stale / 'validation').mkdir()
    (stale / 'validation/__init__.py').write_text('')
    (stale / 'validation/_bootstrap.py').write_text('')
    before = {str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(managed), str(KIT)]), AI_OPS_CHILD_DIAGNOSTICS='1', PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([sys.executable, '-c', code], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1, result.stderr
    parsed = json.loads(result.stdout)
    assert {'code': 'managed_release_mismatch', 'count': 9} in parsed['findings']
    assert 'short-secret' not in result.stdout + result.stderr
    assert {str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()} == before


def test_valid_pass_keeps_actual_success_and_no_failure_diagnostic(tmp_path, monkeypatch):
    result = run_fixture(tmp_path, monkeypatch, json.dumps(document([])), rc=0)
    assert result[0]['status'] == 'pass' and result[0]['returncode'] == 0
    assert result[0]['diagnostics'] == []


def test_emitter_does_not_leak_unexpected_exception_or_retry(capsys, monkeypatch):
    from ai_ops_kit.validation import validate_ai_ops_child as validator
    monkeypatch.setenv("AI_OPS_CHILD_DIAGNOSTICS", "1")
    calls = []
    def failed():
        calls.append(1)
        print('arbitrary-secret-exception')
        raise ValueError('arbitrary-secret-exception')
    monkeypatch.setattr(validator, "main", failed)
    assert validator.entry() == 1
    output = capsys.readouterr()
    assert calls == [1] and not output.err
    assert 'arbitrary-secret-exception' not in output.out
    assert json.loads(output.out)['findings'] == [{'code': 'child_validation_failed'}]


def test_emitter_cancellation_is_not_accepted_or_retried(monkeypatch):
    from ai_ops_kit.validation import validate_ai_ops_child as validator
    monkeypatch.setenv("AI_OPS_CHILD_DIAGNOSTICS", "1")
    calls = []
    def cancelled():
        calls.append(1)
        raise KeyboardInterrupt
    monkeypatch.setattr(validator, "main", cancelled)
    with pytest.raises(KeyboardInterrupt):
        validator.entry()
    assert calls == [1]
