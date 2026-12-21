"""DCO: новые вклады несут Signed-off-by; каркас документов на месте.

Инженерная половина #1643: Developer Certificate of Origin для *новых* коммитов.
Юридический вердикт по вкладам до смены лицензии этим файлом не выдаётся.

Проверка диапазона коммитов идёт через pytest (как заголовок PR): инвариант
«проверка не живёт только в workflow». Признак ворот — DCO_CHECK=1 от шага CI.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2]

# Типичный trailer DCO 1.1: Signed-off-by: Name <email>
SIGNED_OFF = re.compile(
    r"^Signed-off-by:\s+\S.*\S\s+<[^<>\s]+@[^<>\s]+>\s*$",
    re.MULTILINE,
)


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(KIT), *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@pytest.mark.contract
def test_dco_txt_is_developer_certificate_of_origin_1_1():
    text = (KIT / "DCO.txt").read_text(encoding="utf-8")
    assert "Developer Certificate of Origin" in text
    assert "Version 1.1" in text
    assert "By making a contribution to this project, I certify that:" in text


@pytest.mark.contract
def test_contributing_requires_signed_off_by_for_new_work():
    ru = (KIT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    en = (KIT / "CONTRIBUTING.en.md").read_text(encoding="utf-8")
    for text in (ru, en):
        assert "Signed-off-by" in text
        assert "DCO.txt" in text
        assert "#1643" in text


@pytest.mark.contract
def test_contributors_scaffold_does_not_invent_pre_rewrite_authors():
    text = (KIT / "CONTRIBUTORS.md").read_text(encoding="utf-8")
    assert "TODO" in text
    assert "#1643" in text
    assert "не выдумывать" in text.lower()
    # Раздел до переписи — каркас без списка имён (нет маркированного перечня авторов).
    section = text.split("## Авторы до переписи истории", 1)[-1]
    assert not re.search(r"(?m)^\s*[-*]\s+\*\*[^*]+\*\*", section), (
        "в каркасе до переписи появился список имён — нужен одобренный юристом перечень, "
        "а не догадки"
    )


@pytest.mark.contract
def test_notice_marks_pre_rewrite_attribution_as_open():
    text = (KIT / "NOTICE.md").read_text(encoding="utf-8")
    assert "#1643" in text
    assert "TODO" in text
    assert "открытый юридический вопрос" in text.lower() or "open legal" in text.lower()


@pytest.mark.contract
def test_pr_template_mentions_signed_off_by():
    text = (KIT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
    assert "Signed-off-by" in text
    assert "DCO" in text


def _commit_message(commit: str) -> str:
    r = _git("log", "-1", "--format=%B", commit)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.mark.contract
def test_pull_request_commits_carry_signed_off_by():
    """Ворота PR: каждый не-merge коммит диапазона base..head с Signed-off-by."""
    if os.environ.get("DCO_CHECK") != "1":
        pytest.skip("DCO_CHECK не задан — запуск вне шага ворот, проверять диапазон нечего")

    base = os.environ.get("DCO_BASE_SHA", "").strip()
    head = os.environ.get("DCO_HEAD_SHA", "").strip()
    if not base or not head:
        pytest.fail(
            "шаг ворот DCO запущен, а DCO_BASE_SHA/DCO_HEAD_SHA не переданы: "
            "проверка объявлена и не исполняется"
        )

    rev_range = f"{base}..{head}"
    listed = _git("log", "--no-merges", "--format=%H", rev_range)
    if listed.returncode != 0:
        pytest.fail(
            f"не удалось прочитать коммиты {rev_range}: {listed.stderr.strip()}\n"
            "нужен checkout с достаточной историей (fetch-depth: 0)"
        )

    commits = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    if not commits:
        # Пустой диапазон на PR почти не бывает; это не «успех молча», а нечего проверять.
        pytest.skip(f"в диапазоне {rev_range} нет не-merge коммитов")

    missing: list[str] = []
    for commit in commits:
        subject = _git("log", "-1", "--format=%s", commit).stdout.strip()
        body = _commit_message(commit)
        if not SIGNED_OFF.search(body):
            missing.append(f"{commit[:12]} {subject}")

    assert not missing, (
        "Коммиты без Signed-off-by (DCO 1.1, см. DCO.txt и CONTRIBUTING.md):\n  "
        + "\n  ".join(missing)
        + "\n\nДобавьте trailer: git commit --amend -s   или   git rebase и commit -s"
    )


@pytest.mark.contract
def test_dco_gate_without_flag_does_not_fail_foreign_jobs(monkeypatch):
    """Чужая джоба с GITHUB_EVENT_NAME=pull_request не должна краснеть сама."""
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.delenv("DCO_CHECK", raising=False)
    monkeypatch.delenv("DCO_BASE_SHA", raising=False)
    monkeypatch.delenv("DCO_HEAD_SHA", raising=False)
    with pytest.raises(pytest.skip.Exception) as exc:
        test_pull_request_commits_carry_signed_off_by()
    assert "Skipped" in type(exc.value).__name__, f"чужая джоба покраснела: {exc.value}"
