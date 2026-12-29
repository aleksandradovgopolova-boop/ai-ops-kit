"""Комментарий не меняет состав выпуска; значимые изменения остаются блокирующими."""
from copy import deepcopy
import hashlib
import subprocess

import pytest

from ai_ops_kit.devtools import release_plan as model, release_plan_sources as sources
from test_release_plan_sources import source_case as _source_case_fixture

pytestmark = pytest.mark.unit


@pytest.fixture
def source_case(tmp_path):
    return _source_case_fixture.__wrapped__(tmp_path)


def _change_issues(client, monkeypatch, transform, *, after=1):
    original, reads = client.read_page, []

    def read(path, params=None):
        value = deepcopy(original(path, params))
        if path.endswith("/issues"):
            before = deepcopy(value)
            if len(reads) >= after:
                transform(value)
            reads.append((before, deepcopy(value)))
        return value

    monkeypatch.setattr(client, "read_page", read)
    return reads


def _metadata(rows):
    rows[0].update(comments=1, updated_at="2026-12-29T12:00:00Z")


@pytest.mark.parametrize("change", ["comments", "updated_at", "both", "order"])
def test_comment_metadata_preserves_collected_plan(source_case, monkeypatch, change):
    root, client = source_case
    prior = model.build(root, sources.capture(root, client))

    def update(rows):
        if change == "order":
            rows.reverse()
        else:
            for key, value in (("comments", 1), ("updated_at", "2026-12-29T12:00:00Z")):
                if change in (key, "both"):
                    rows[0][key] = value

    reads = _change_issues(client, monkeypatch, update)
    snapshot = sources.capture(root, client)
    assert reads[1][0] != reads[1][1]  # Изменение ответа действительно произошло.
    assert snapshot["complete"] and len(reads) == 2
    result = model.build(root, snapshot)
    assert result["plan_ready"]
    assert result["semantic_fingerprint"] == prior["semantic_fingerprint"]
    assert result["blockers"] == prior["blockers"]
    assert not result["release_ready"] and result["publication_authorized"] is None


@pytest.mark.parametrize("field,value", [
    ("state", "open"), ("body", "Уточнённые требования"), ("title", "Другая задача"),
    ("labels", [{"id": 7, "name": "critical"}]), ("milestone", {"number": 2}),
    ("assignee", {"login": "owner"}), ("closed_at", None),
])
def test_meaningful_issue_change_still_invalidates_capture(source_case, monkeypatch, field, value):
    root, client = source_case
    reads = _change_issues(client, monkeypatch, lambda rows: rows[0].update({field: value}))
    snapshot = sources.capture(root, client)
    assert reads[1][0] != reads[1][1]
    assert not snapshot["complete"]
    assert snapshot["diagnostic"] == {"code": "issues_changed", "field": "issues"}
    result = model.build(root, snapshot)
    assert not result["plan_ready"] and not result["release_ready"]


@pytest.mark.parametrize("change", ["added", "removed", "number"])
def test_changed_issue_inventory_still_invalidates_capture(source_case, monkeypatch, change):
    root, client = source_case

    def update(rows):
        if change == "added":
            rows.append({"id": 100, "number": 100, "state": "open"})
        elif change == "removed":
            rows.pop()
        else:
            rows[0]["number"] = 100

    reads = _change_issues(client, monkeypatch, update)
    snapshot = sources.capture(root, client)
    assert reads[1][0] != reads[1][1]
    assert not snapshot["complete"] and snapshot["diagnostic"]["code"] == "issues_changed"


@pytest.mark.parametrize("identity", [None, True, 0, -1, "9", 99])
def test_invalid_or_ambiguous_issue_identity_never_admits_snapshot(source_case, monkeypatch, identity):
    root, client = source_case
    reads = _change_issues(client, monkeypatch, lambda rows: rows[0].update(id=identity))
    snapshot = sources.capture(root, client)
    assert reads[1][0] != reads[1][1]
    assert not snapshot["complete"]
    assert snapshot["diagnostic"]["code"] in ("collection_page_invalid", "collection_identity_duplicate")
    assert not model.build(root, snapshot)["release_ready"]


def test_comment_before_deploy_preserves_files_git_and_request_budget(source_case, monkeypatch):
    root, client = source_case
    before = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts}
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root)
    snapshot = sources.capture(root, client)
    report = model.build(root, snapshot)
    initial_reads = len([p for p, _ in client.calls if p.endswith("/issues")])
    reads = _change_issues(client, monkeypatch, _metadata, after=0)
    sources.verify_projection(root, report, client)
    assert reads[0][0] != reads[0][1]
    assert initial_reads == 2 and len(reads) == 1
    assert len([p for p, _ in client.calls if p.endswith("/issues")]) == 3
    assert before == {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts}
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root) == head
    assert not subprocess.check_output(["git", "status", "--porcelain"], cwd=root).strip()


@pytest.mark.parametrize("field,value", [("state", "open"), ("body", "Новые требования"),
                                        ("labels", [{"name": "critical"}])])
def test_meaningful_issue_change_before_deploy_still_blocks(source_case, monkeypatch, field, value):
    root, client = source_case
    report = model.build(root, sources.capture(root, client))
    reads = _change_issues(client, monkeypatch, lambda rows: rows[0].update({field: value}), after=0)
    with pytest.raises(sources.SnapshotError, match="projection issue source changed"):
        sources.verify_projection(root, report, client)
    assert reads[0][0] != reads[0][1]
