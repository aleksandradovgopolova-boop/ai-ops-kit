# -*- coding: utf-8 -*-
"""`candidates sync-issues`: сверка трекера с задачами-кандидатами на ФЕЙКОВОМ клиенте (без GitHub).

Ядро — чистая оркестрация: желаемое (issue-предложение на каждого открытого кандидата) сводится с
существующим через инъектируемый порт. Тесты держат порт в памяти — проверяют СОСТАВ решения, а не
сеть. Зеркалит стиль test_roadmap_issue_sync.py.

Обязательные проверки capability:
  * positive     — открытый кандидат → создаётся issue с призывом «как принять в план»;
  * fail-closed  — второй прогон подряд ничего не делает (идемпотентно); ушедший кандидат закрывается;
  * side-effect  — issue, заведённое ранее (по маркеру), усыновляется, а не дублируется;
  * dedup        — кандидат-направление по умолчанию НЕ заводится (у него уже есть эпик roadmap-sync);
  * dry-run      — apply=False не делает ни одной мутации клиента.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2]
if str(KIT) not in sys.path:
    sys.path.insert(0, str(KIT))

from ai_ops_kit.planning import candidate_issue_sync as s   # noqa: E402

pytestmark = pytest.mark.unit


class FakeClient:
    """Порт трекера в памяти: держит issue, раздаёт номера, пишет действия в журнал."""

    def __init__(self, seed=None):
        self._issues = {i.number: i for i in (seed or [])}
        self._next = (max(self._issues, default=100)) + 1
        self.log = []

    def list(self):
        return list(self._issues.values())

    def create(self, title, body, labels):
        n = self._next
        self._next += 1
        self._issues[n] = s.Issue(number=n, title=title, body=body, state="open")
        self.log.append(("create", n))
        return n

    def edit(self, number, body):
        old = self._issues[number]
        self._issues[number] = s.Issue(number, old.title, body, old.state)
        self.log.append(("edit", number))

    def reopen(self, number):
        old = self._issues[number]
        self._issues[number] = s.Issue(number, old.title, old.body, "open")
        self.log.append(("reopen", number))

    def close(self, number):
        old = self._issues[number]
        self._issues[number] = s.Issue(number, old.title, old.body, "closed")
        self.log.append(("close", number))


def _finding(oid="obs-1", title="Разобрать наблюдение: флак в CI", rationale="тест мигает"):
    return {"id": f"cand-{oid}", "title": title, "source": "child-finding",
            "rationale": rationale}


def _direction(gid="checks-that-run", title="Декомпозировать направление: проверки"):
    return {"id": f"cand-dir-{gid}", "title": title, "source": "roadmap-direction",
            "source_goal": gid, "rationale": "направление без работ"}


# ── positive ──

def test_open_candidate_creates_issue_with_accept_call_to_action():
    c = FakeClient()
    plan = s.sync([_finding()], c, apply=True)
    assert len(plan.creates) == 1
    iss = c.list()[0]
    assert s.LABEL == "task-candidate"
    # Тело несёт маркер, призыв к приёму и явную оговорку «issue не пишет план».
    assert "<!-- candidate-sync: cand-obs-1 -->" in iss.body
    assert "candidates accept cand-obs-1" in iss.body
    assert "--goal" in iss.body                              # у находки нет направления
    assert "НЕ кладёт" in iss.body and "plan.yaml" in iss.body


# ── fail-closed: идемпотентность и закрытие ушедшего ──

def test_second_run_is_a_noop():
    c = FakeClient()
    s.sync([_finding()], c, apply=True)
    c.log.clear()
    plan2 = s.sync([_finding()], c, apply=True)
    assert plan2.in_sync, [(a.kind, a.key) for a in plan2.actions]
    assert c.log == []


def test_vanished_candidate_gets_its_issue_closed():
    c = FakeClient()
    s.sync([_finding()], c, apply=True)
    # Находка закрыта/принята — кандидата больше нет: issue закрывается.
    plan = s.sync([], c, apply=True)
    assert plan.closes, "issue ушедшего кандидата должно закрываться"
    assert all(i.state == "closed" for i in c.list())


# ── side-effect: усыновление ранее заведённого issue ──

def test_adopts_existing_issue_by_marker_without_duplicating():
    seed = [s.Issue(200, "Разобрать наблюдение: флак в CI",
                    "<!-- candidate-sync: cand-obs-1 -->\nстарое тело", "open")]
    c = FakeClient(seed)
    plan = s.sync([_finding()], c, apply=True)
    assert plan.creates == [], "усыновление не должно плодить дубли"
    # тело дрейфнуло → обновление того же номера, не новый issue
    assert {i.number for i in c.list()} == {200}
    assert any(a.kind == "update" and a.number == 200 for a in plan.actions)


# ── dedup против roadmap-sync ──

def test_roadmap_direction_candidate_is_skipped_by_default():
    # Направление уже получает эпик от roadmap-sync — candidate-sync его НЕ дублирует.
    c = FakeClient()
    plan = s.sync([_direction()], c, apply=True)
    assert plan.in_sync, "направление по умолчанию не материализуется candidate-sync"
    assert c.list() == []


def test_roadmap_direction_included_behind_seam():
    # Шов: политику можно перевернуть одним флагом (не вшитое допущение).
    c = FakeClient()
    plan = s.sync([_direction()], c, apply=True, include_roadmap_directions=True)
    assert len(plan.creates) == 1
    assert c.list()[0].body.count("candidate-sync: cand-dir-checks-that-run") == 1


def test_mixed_union_only_findings_materialize_by_default():
    c = FakeClient()
    plan = s.sync([_finding("obs-a"), _direction(), _finding("obs-b")], c, apply=True)
    assert len(plan.creates) == 2
    keys = {a.key for a in plan.creates}
    assert keys == {"cand-obs-a", "cand-obs-b"}


# ── dry-run ──

def test_dry_run_makes_no_client_mutations():
    c = FakeClient()
    plan = s.sync([_finding()], c, apply=False)
    assert not plan.in_sync            # есть что делать
    assert c.log == []                 # но клиент не тронут
    assert c.list() == []


def test_parse_key_reads_marker_only():
    assert s.parse_key(s.Issue(1, "x", "<!-- candidate-sync: cand-obs-9 -->\n...", "open")) \
        == "cand-obs-9"
    assert s.parse_key(s.Issue(2, "x", "не наше issue", "open")) is None


@pytest.mark.parametrize("candidate", [_finding("obs-проба-ё"),
                                       {"source": "outcome-decision", "id": "cand-decision-search.v2",
                                        "source_feature": "search.v2", "title": "Поиск"}])
def test_cli_tracker_retry_previews_committed_issue_without_duplicate(tmp_path, monkeypatch, capsys, candidate):
    import json
    import subprocess
    from ai_ops_kit.cli import candidates_cli, roadmap_sync_cli

    rows = []
    writes = []

    def run(client, args, *, input=None, check=True):
        if args[0] == "api":
            selected = [row for label, row in rows if f"labels={label}" in args]
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps(selected))
        if args[:2] == ["label", "create"]:
            writes.append(("label", args[2]))
            return subprocess.CompletedProcess(args, 0)
        assert args[:2] == ["issue", "create"]
        label = args[args.index("--label") + 1]
        writes.append(("create", label))
        rows.append((label, {"number": 101, "title": args[args.index("--title") + 1],
                             "body": input, "state": "OPEN"}))
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(roadmap_sync_cli.GhIssueClient, "_run", run)
    def sync(apply):
        return candidates_cli._sync_issues(tmp_path, [candidate], apply, True)

    assert sync(True) == 2
    refusal = json.loads(capsys.readouterr().out)
    assert refusal["ok"] is False and "./ai-ops candidates sync-issues" in refusal["next_step"]
    assert "--apply" not in refusal["next_step"]
    assert sync(False) == 0
    assert json.loads(capsys.readouterr().out)["in_sync"] is True
    assert sync(True) == 0
    assert json.loads(capsys.readouterr().out)["in_sync"] is True
    assert writes == [("label", s.LABEL), ("create", s.LABEL)]


@pytest.mark.parametrize("source", ["findings/from-children/broken.yaml", "features/f/outcome-contract.yaml"])
def test_cli_unreadable_tracker_inputs_stop_before_github(tmp_path, monkeypatch, capsys, source):
    import json
    from ai_ops_kit.cli import ai_ops_cli, roadmap_sync_cli

    path = tmp_path / source
    path.parent.mkdir(parents=True)
    path.write_bytes(b"kind: [")
    def unexpected_call(*args, **kwargs):
        pytest.fail("incomplete source reached GitHub")
    monkeypatch.setattr(roadmap_sync_cli.GhIssueClient, "_run", unexpected_call)
    assert ai_ops_cli.main(["candidates", str(tmp_path), "sync-issues", "--apply", "--json"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert path.name in report["error"] and report["next_step"]
    assert path.read_bytes() == b"kind: ["


def test_cli_missing_gh_has_action_in_json(tmp_path, monkeypatch, capsys):
    import json
    from ai_ops_kit.cli import ai_ops_cli, roadmap_sync_cli

    def missing(*args, **kwargs):
        raise FileNotFoundError("gh")
    monkeypatch.setattr(roadmap_sync_cli.GhIssueClient, "_run", missing)
    assert ai_ops_cli.main(["candidates", str(tmp_path), "sync-issues", "--json"]) == 2
    assert "GitHub CLI" in json.loads(capsys.readouterr().out)["next_step"]


def test_cli_reads_old_closed_candidate_across_pages_and_reopens(tmp_path, monkeypatch, capsys):
    import json
    import subprocess
    from ai_ops_kit.cli import candidates_cli, roadmap_sync_cli

    candidate = _finding()
    issue = {"number": 777, "title": "old", "body": s.candidate_body(candidate), "state": "closed"}
    pr = dict(issue, number=12, state="open", pull_request={})
    pages = []
    writes = []
    def run(client, args, **kwargs):
        if args[0] == "api":
            assert f"labels={s.LABEL}" in args and "per_page=100" in args
            page = int(args[-1].split("=")[1])
            pages.append(page)
            rows = [pr] * 100 if page <= 5 else [issue]
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps(rows))
        assert args == ["issue", "reopen", "777"]
        writes.append(777)
        issue["state"] = "open"
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(roadmap_sync_cli.GhIssueClient, "_run", run)
    for apply, expected in [(False, False), (True, False), (False, True)]:
        assert candidates_cli._sync_issues(tmp_path, [candidate], apply, True) == 0
        assert json.loads(capsys.readouterr().out)["in_sync"] is expected
    assert pages == list(range(1, 7)) * 3
    assert writes == [777]


def test_strict_source_rejects_broken_feature_link(tmp_path):
    from ai_ops_kit.cli.candidates_cli import outcome_decision_candidates

    feature = tmp_path / "features" / "project"
    feature.parent.mkdir()
    try:
        feature.symlink_to(tmp_path / "unavailable", target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks unavailable")
    with pytest.raises(FileNotFoundError, match="project"):
        outcome_decision_candidates(tmp_path, strict=True)


def test_strict_source_rejects_fifo_without_opening(tmp_path, monkeypatch):
    import os
    from ai_ops_kit.cli.candidates_cli import _load_outcome_doc

    if not hasattr(os, "mkfifo"):
        pytest.skip("requires FIFO")
    fifo = tmp_path / "outcome-contract.yaml"
    os.mkfifo(fifo)
    def unexpected_read(*args, **kwargs):
        pytest.fail("opened a FIFO for reading")
    monkeypatch.setattr(Path, "read_text", unexpected_read)
    assert _load_outcome_doc(fifo) is None
    with pytest.raises(ValueError, match="обычный файл"):
        _load_outcome_doc(fifo, strict=True)


def test_gh_transport_exchanges_utf8_independently_of_local_encoding(tmp_path, monkeypatch):
    import subprocess
    from ai_ops_kit.cli.roadmap_sync_cli import GhIssueClient

    def run(args, *, encoding, input, **kwargs):
        assert encoding == "utf-8" and input == "Проверено"
        return subprocess.CompletedProcess(args, 0)
    monkeypatch.setattr(subprocess, "run", run)
    client = GhIssueClient(tmp_path, label=s.LABEL, description="Задача-кандидат")
    client.edit(42, "Проверено")
