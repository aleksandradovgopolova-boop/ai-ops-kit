"""Ограниченная диагностика child-validator: свободный вывод не покидает subprocess-result.

Внутренний opt-in протокол не авторизует источник проверки. Решение PASS/FAIL всегда
остаётся фактическим exit кодом прежнего процесса, а не полем полученного JSON.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

FLAG = 'AI_OPS_CHILD_DIAGNOSTICS'
KIND = 'ai-ops-child-diagnostics'


class Finding(TypedDict):
    code: Literal['managed_release_mismatch', 'child_validation_failed']
    count: NotRequired[int]


class DiagnosticResult(TypedDict):
    diagnostics_status: Literal['available', 'unavailable']
    diagnostics: NotRequired[list[Finding]]


class CheckResult(TypedDict):
    check: str
    status: Literal['pass', 'fail']
    returncode: int
    diagnostics_status: NotRequired[Literal['available', 'unavailable']]
    diagnostics: NotRequired[list[Finding]]


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('duplicate diagnostic key')
        obj[key] = value
    return obj


def _parse(stdout: str, stderr: str, returncode: int) -> DiagnosticResult:
    unavailable: DiagnosticResult = {'diagnostics_status': 'unavailable'}
    if stderr or len(stdout) > 4096:
        return unavailable
    try:
        doc = json.loads(stdout, object_pairs_hook=_unique_object)
    except (ValueError, TypeError, RecursionError):
        return unavailable
    if (not isinstance(doc, dict) or set(doc) != {'kind', 'schema_version', 'findings'}
            or doc['kind'] != KIND or type(doc['schema_version']) is not int or doc['schema_version'] != 1):
        return unavailable
    findings = doc['findings']
    if not isinstance(findings, list) or len(findings) > 2 or bool(findings) != bool(returncode):
        return unavailable
    safe: list[Finding] = []
    seen: set[str] = set()
    for f in findings:
        if not isinstance(f, dict):
            return unavailable
        code = f.get('code')
        if not isinstance(code, str) or code in seen:
            return unavailable
        seen.add(code)
        if code == 'managed_release_mismatch' and set(f) == {'code', 'count'}:
            count = f['count']
            if type(count) is not int or not 1 <= count <= 1_000_000:
                return unavailable
            safe.append({'code': 'managed_release_mismatch', 'count': count})
        elif code == 'child_validation_failed' and set(f) == {'code'}:
            safe.append({'code': 'child_validation_failed'})
        else:
            return unavailable
    return {'diagnostics_status': 'available', 'diagnostics': safe}


def run_validators(names: list[list[str]], ci: Path, managed: Path) -> list[CheckResult]:
    """Прежние source/argv/PYTHONPATH; legacy запускается один раз и не публикует raw fallback."""
    env = dict(os.environ, PYTHONIOENCODING='utf-8',
               PYTHONPATH=os.pathsep.join([str(managed), os.environ.get('PYTHONPATH', '')]))
    env.pop(FLAG, None)
    results: list[CheckResult] = []
    for n in names:
        child = n[0] == 'validate_ai_ops_child.py'
        process_env = dict(env, **{FLAG: '1'}) if child else env
        r = subprocess.run([sys.executable, str(ci / n[0])] + n[1:], capture_output=True,
                           text=True, encoding='utf-8', errors='replace', env=process_env)
        result: CheckResult = {'check': ' '.join(n), 'status': 'pass' if r.returncode == 0 else 'fail',
                  'returncode': r.returncode}
        if child:
            result.update(_parse(r.stdout, r.stderr, r.returncode))
        results.append(result)
    return results


def render(results: list[CheckResult]) -> str:
    """Текст создаёт publisher по enum; сторонние значения не становятся текстом причины."""
    lines = []
    for r in results:
        lines.append(f"  {'PASS' if r['status'] == 'pass' else 'FAIL'}  {r['check']}")
        if r['status'] == 'pass':
            continue
        if type(r.get('returncode')) is int:
            lines.append(f"    код выхода: {r['returncode']}")
        if 'diagnostics_status' not in r:
            continue
        for finding in r.get('diagnostics', []):
            if finding['code'] == 'managed_release_mismatch':
                lines.append('    Среди причин: установленная managed-копия отличается от источника '
                             f"проверки — {finding['count']} файлов.")
            elif finding['code'] == 'child_validation_failed':
                lines.append('    Проверка child-установки обнаружила проблемы.')
        if r.get('diagnostics_status') == 'unavailable':
            lines.append('    Подробная причина в безопасном формате недоступна; сырой вывод скрыт.')
        if any(f['code'] == 'managed_release_mismatch' for f in r.get('diagnostics', [])):
            lines.append('    Сверьте источники установки и проверки, затем повторите ./ai-ops validate.')
        else:
            lines.append('    Проверьте .ai-ops.yaml и целостность установки, затем повторите ./ai-ops validate.')
    return '\n'.join(lines)
