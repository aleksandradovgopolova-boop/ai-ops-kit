"""Каждый формат секрета маскируется в выводе `run` и блокируется в коммите (#1633, ревью 4.15.0, R7).

Каналы читают один список (`shared.secret_formats`): скраб вывода инструментов перед evidence
(`engine.tool_broker._scrub_output`), сторож сообщения коммита (`engops.commit_policy`) и детектор
изменённых файлов (`security.security_scan`, гейт no_secrets). Образцы — из теста единого источника:
собраны из фрагментов, чтобы собственный сканер кита не нашёл их на дереве.
"""
from __future__ import annotations

import pytest

from ai_ops_kit.engine import tool_broker
from ai_ops_kit.engops import commit_policy
from ai_ops_kit.shared import secret_formats
from test_secret_formats_single_source import SAMPLES

IDS = sorted(SAMPLES)


@pytest.mark.unit
@pytest.mark.parametrize("fid", IDS)
def test_run_output_masks_each_format(fid):
    shown = tool_broker._scrub_output(f"вывод инструмента: {SAMPLES[fid]} конец")
    assert secret_formats.REDACTION_MARKER in shown
    assert SAMPLES[fid] not in shown


@pytest.mark.unit
@pytest.mark.parametrize("fid", IDS)
def test_commit_with_each_format_in_message_is_blocked(fid):
    verdict = commit_policy.check_commit(["src/app.py"], f"fix: подключение к сервису\n\nключ {SAMPLES[fid]}",
                                         "wi-1", "ENGINEERING")
    assert not verdict["allowed"]
    assert any(h["rule"] == "secret_in_message" for h in verdict["violations"]), verdict


@pytest.mark.unit
def test_commit_guard_reads_the_canonical_list():
    canonical = {rx.pattern for _fid, rx in secret_formats.SECRET_FORMATS}
    assert canonical <= {rx.pattern for rx in commit_policy._SECRET_PATTERNS}


@pytest.mark.unit
def test_github_modern_tokens_were_missed_before():
    """Красный до правки: прежний список знал из GitHub только `ghp_`."""
    found = {fid for fid, rx in secret_formats.SECRET_FORMATS
             for sample in (SAMPLES["github_fine_grained_pat"], SAMPLES["github_app_token"]) if rx.search(sample)}
    assert {"github_fine_grained_pat", "github_app_token"} <= found
