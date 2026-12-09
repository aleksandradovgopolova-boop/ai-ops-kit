"""#1407: секрет не уходит в evidence брокера ни через одно поле события.

Eval класса «утечка секретов в логах и ответах». Событие `tool_broker.execute` ложится в журнал
прогона, в контекст ревьюера (`tool_loop`) и в отчёт о сбое конвейера — поэтому проверяется
событие ЦЕЛИКОМ (сериализованное), а не поле за полем: новое поле с открытым текстом краснеет само.

Красный до правки: скраб затирал только `output_tail`, а команда и путь шли в `target`/`command`
открытым текстом. Образцы — из теста единого источника (собраны из фрагментов, чтобы собственный
сканер кита не нашёл их на дереве). Всё исполняется во временных деревьях, без сети и секретов.
"""
from __future__ import annotations

import shlex
import subprocess

import pytest

from ai_ops_kit.engine import tool_broker as broker
from ai_ops_kit.shared import secret_formats
from tests.unit.test_secret_formats_single_source import SAMPLES

pytestmark = pytest.mark.contract
MARKER = secret_formats.REDACTION_MARKER
FORMATS = sorted(SAMPLES)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "child"
    (root / "src").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=15)
    return root


def _policy(root):
    return broker.sandbox_policy(child_root=root, write_scope=["src/"], allow_network=False)


def _event_text(event):
    """Все строки события, включая вложенные и ключи, — БЕЗ экранирования JSON.

    `json.dumps` экранирует кавычки и переводы строк, и секрет с ними (`api_key = "…"`, блок
    приватного ключа) не находился бы в сериализации, даже лёжа в событии открытым текстом.
    """
    if isinstance(event, str):
        return event
    if isinstance(event, dict):
        return "\n".join(_event_text(k) + "\n" + _event_text(v) for k, v in event.items())
    if isinstance(event, (list, tuple)):
        return "\n".join(_event_text(v) for v in event)
    return str(event)


@pytest.mark.parametrize("fid", FORMATS)
def test_secret_in_command_is_masked_but_executed(repo, fid):
    """positive + side-effect: процесс получил настоящее значение, evidence — только маркер."""
    secret = SAMPLES[fid]
    event = broker.execute({"op": "shell", "command": f"echo {shlex.quote(secret)} > src/out.txt"},
                           repo, _policy(repo))
    assert event["allowed"] is True and event["ok"] is True, event
    assert (repo / "src/out.txt").read_text(encoding="utf-8").strip() == secret
    assert secret not in _event_text(event)
    assert MARKER in event["command"] and MARKER in event["target"]


def test_masking_keeps_the_rest_of_the_command(repo):
    secret = SAMPLES["github_pat"]
    event = broker.execute({"op": "shell", "command": f"echo pytest-{secret} > src/out.txt"},
                           repo, _policy(repo))
    assert event["command"] == f"echo pytest-{MARKER} > src/out.txt"


def test_secret_in_denied_command_is_masked(repo):
    """Отказ политики пишет событие раньше исполнения — и оно тоже не несёт секрет."""
    secret = SAMPLES["github_fine_grained_pat"]
    event = broker.execute({"op": "shell",
                            "command": f"curl -H 'Authorization: token {secret}' https://example.invalid"},
                           repo, _policy(repo))
    assert event["allowed"] is False
    assert secret not in _event_text(event)


@pytest.mark.parametrize("op", ["read", "write"])
def test_secret_in_path_is_masked(repo, op):
    secret = SAMPLES["huggingface_token"]
    absolute = str(repo / "src" / f"{secret}.txt")
    event = broker.execute({"op": op, "path": absolute, "content": "x"}, repo, _policy(repo))
    assert event["path_normalized_from"] and event["target"]
    assert secret not in _event_text(event)


def test_scrub_failure_withholds_the_command(repo, monkeypatch):
    """fail-closed: не смогли затереть — поле не показывается, а не отдаётся открытым."""
    from ai_ops_kit.security import security_scan

    class Broken:
        def sub(self, *_args):
            raise RuntimeError("скраб сломан")

    secret = SAMPLES["anthropic_api_key"]
    monkeypatch.setattr(security_scan, "SECRET_PATTERNS", [("broken", Broken())])
    event = broker.execute({"op": "shell", "command": f"echo {shlex.quote(secret)} > src/out.txt"},
                           repo, _policy(repo))
    assert secret not in _event_text(event)
    assert all("OUTPUT-WITHHELD" in event[field] for field in ("command", "target", "reason"))
    assert event["op"] == "shell", "вид операции принадлежит брокеру и остаётся читаемым"
    assert event["allowed"] is True and event["ok"] is True


def test_private_key_body_is_masked_not_only_header(repo):
    """Ревью: шаблон по одному заголовку PEM оставлял base64-тело ключа в evidence."""
    body = "MIIE" + "B" * 40
    secret = "-----BEGIN " + "PRIVATE KEY-----\n" + body + "\n-----END " + "PRIVATE KEY-----"
    event = broker.execute({"op": "shell", "command": f"echo {shlex.quote(secret)} > src/key.txt"},
                           repo, _policy(repo))
    assert body not in _event_text(event)
    assert (repo / "src/key.txt").read_text(encoding="utf-8").strip() == secret


def test_unknown_op_with_secret_is_masked(repo):
    """`op` приходит от модели: сырым остаётся только известный вид операции."""
    secret = SAMPLES["groq_api_key"]
    event = broker.execute({"op": f"exfil {secret}", "path": "src/x.txt"}, repo, _policy(repo))
    assert event["allowed"] is False
    assert secret not in _event_text(event)


def test_tool_loop_report_carries_no_secret(repo):
    """Ревью: транскрипт tool-loop брал команду из action модели в обход скраба события."""
    from ai_ops_kit.engine import tool_loop

    secret = SAMPLES["github_app_token"]
    contexts = []
    actions = iter([{"op": "shell", "command": f"echo {secret} > src/out.txt"}, {"done": True}])

    def proposer(context):
        contexts.append(context)
        return next(actions)

    report = tool_loop.run_loop(proposer, repo, _policy(repo), max_steps=3)
    assert report["transcript"][0]["what"], report["transcript"]
    assert secret not in _event_text(report)
    assert secret not in "\n".join(contexts[1:])
