"""Тесты замера хранилища #1415 (`ai_ops_kit/devtools/storage_spike.py`).

Замер ничего в ките не меняет; тесты проверяют, что его проверки целостности не врут: целый файл
признаётся целым, разорванный — нет, а конкурентная дозапись действительно происходит.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_ops_kit.devtools import storage_spike as spike
from ai_ops_kit.shared import lifecycle_store


@pytest.mark.unit
def test_built_journal_is_accepted_by_kit_reader(tmp_path: Path) -> None:
    """Готовый журнал замера проходит проверку цепочки самого кита — иначе замер мерил бы не то."""
    jp = tmp_path / "lifecycle-journal.jsonl"
    spike.build_journal(jp, [spike.make_event(i) for i in range(12)])

    assert lifecycle_store.journal_read(jp)["ok"] is True
    assert spike.check_journal(jp, 12)["intact"] is True


@pytest.mark.unit
def test_concurrent_journal_append_writes_every_event(tmp_path: Path) -> None:
    """positive + side-effect: процессы с общим стартом дописали ровно P×K целых событий."""
    jp = tmp_path / "lifecycle-journal.jsonl"

    run = spike.run_parallel(spike._w_journal, 2, (str(jp), 5))
    result = spike.check_journal(jp, 10)

    assert run["worker_failures"] == 0 and run["exit_codes"] == [0]
    assert jp.stat().st_size > 0 and result["lines"] == 10
    assert result["intact"] is True and result["seq_contiguous"] is True


@pytest.mark.unit
def test_torn_and_glued_lines_are_not_intact(tmp_path: Path) -> None:
    """fail-closed: разорванная и склеенная строки — нарушение, а не «строк столько же»."""
    path = tmp_path / "log.jsonl"
    good = json.dumps({"pad": "xx"})
    path.write_text(f"{good}\n{good[:5]}\n{good}{good}\n", encoding="utf-8")

    result = spike.check_lines(path, 3, pad=2)

    assert result["intact"] is False
    assert result["torn"] == 2 and result["whole"] == 1 and result["lost"] == 2


@pytest.mark.unit
def test_truncated_pad_is_malformed(tmp_path: Path) -> None:
    """fail-closed: разбирающаяся, но обрезанная запись не засчитывается целой."""
    path = tmp_path / "log.jsonl"
    path.write_text(json.dumps({"pad": "x"}) + "\n", encoding="utf-8")

    result = spike.check_lines(path, 1, pad=2)

    assert result["malformed"] == 1 and result["intact"] is False


@pytest.mark.unit
def test_seq_gap_breaks_journal_check(tmp_path: Path) -> None:
    """fail-closed: выпавшее событие в середине журнала ловится цепочкой и пропуском seq."""
    jp = tmp_path / "lifecycle-journal.jsonl"
    spike.build_journal(jp, [spike.make_event(i) for i in range(5)])
    lines = jp.read_text(encoding="utf-8").splitlines()
    jp.write_text("\n".join(lines[:2] + lines[3:]) + "\n", encoding="utf-8")

    result = spike.check_journal(jp, 5)

    assert result["intact"] is False and result["chain_ok"] is False


@pytest.mark.unit
def test_exhausted_budget_is_reported_not_hidden() -> None:
    """Вышедшее время называется в отчёте, а не превращается в пустой «успешный» раздел."""
    report = spike.run("quick", ("journal", "history"), max_seconds=-1)

    assert report["sections"] == {}
    assert [n["section"] for n in report["not_measured"]] == ["journal", "history"]


@pytest.mark.unit
def test_unknown_section_is_not_executed(capsys: pytest.CaptureFixture[str]) -> None:
    assert spike.main(["--sections", "nope"]) == 2
    assert "НЕ ИСПОЛНЕНО" in capsys.readouterr().err
