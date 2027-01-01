"""Публикуется allowlist; owner-снимок и канонические данные не теряются."""
from copy import deepcopy
import json
from pathlib import Path
import re
import socket
import subprocess
import sys

import pytest

from dashboard import build_data, public_snapshot

ROOT = Path(__file__).resolve().parents[2]
CANARIES = ("Demo Workspace 7E91", "https://internal.invalid/customer/private-7e91", "work-private-7e91")
pytestmark = pytest.mark.unit


def owner_data():
    note = dict(zip(("name", "url", "id"), CANARIES))
    return {
        "generated_at": "2027-01-01T10:00:00+00:00", "version": "4.22.1", "channel": "qualification",
        "goals": {"total": 9, "achieved": 4, "active": 3, "paused": 2, "titles": note},
        "capability_map": {"commands": 39, "roles": 42, "gates": 37, "enforced": 23, "advisory": 14},
        "discovery": {"evidence": 5, "decisions": 2, "requests": 4, "experiments": 1},
        "metrics": {"field_readout": {"people": 1, "repositories": 3, "rows": [note]},
                    "observations": [{"private": note}]},
        "work_now": [note], "issues": [note, note], "decisions": {"owner": [note], "team": []},
        "release_plan": None, "brief": note, "modals": {"owner": note}, "repo": note,
        "standalone": True, "github_sources": note, "metadata": {"comment": "<!-- " + CANARIES[0] + " -->"},
        "future_free_form_field": note,
    }


def assert_no_canaries(value):
    # Не печатать содержимое потенциально приватного снимка при отказе.
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    assert all(item not in text for item in CANARIES), "private fixture escaped public boundary"


def test_allowlist_drops_all_free_form_channels_and_keeps_public_counts():
    raw = owner_data()
    before = deepcopy(raw)
    safe = public_snapshot.project(raw)
    assert_no_canaries(safe)
    assert raw == before
    assert safe["goals"] == {"total": 9, "achieved": 4, "active": 3, "paused": 2}
    assert safe["public_metrics"] == {"active_work": 1, "open_issues": 2, "owner_decisions": 1,
                                      "team_decisions": 0, "field_people": 1, "field_projects": 3}
    assert safe["capability_map"]["gates"] == 37 and safe["discovery"]["evidence"] == 5
    assert not {"brief", "modals", "standalone", "github_sources", "metadata"} & safe.keys()
    assert safe["repo"] == {"owner": "aleksandradovgopolova-boop", "name": "ai-ops-kit"}
    assert public_snapshot.project(safe) == safe


def test_unknown_or_wrongly_typed_metric_never_becomes_zero_or_private_text():
    raw = owner_data()
    raw["goals"].update(total=CANARIES[0], active=True, paused=-1)
    raw["version"], raw["channel"], raw["generated_at"] = CANARIES
    safe = public_snapshot.project(raw)
    assert_no_canaries(safe)
    assert all(safe["goals"][key] is None for key in ("total", "active", "paused"))
    assert safe["version"] is None and safe["channel"] is None and safe["generated_at"] is None


def test_real_parent_entrypoint_exports_same_safe_json_html_and_preserves_owner(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True, capture_output=True)
    (project / "VERSION").write_text("4.22.1\n")
    dashboard = project / "dashboard"
    dashboard.mkdir()
    template = dashboard / "index.html"
    template.write_bytes((ROOT / "dashboard/index.html").read_bytes())
    raw = owner_data()
    build_data.sync_snapshot(template, raw)  # доказать наличие canary ДО исправляющего действия
    assert CANARIES[0] in template.read_text()
    (dashboard / "data.json").write_text(json.dumps(raw))
    monkeypatch.setattr(build_data, "__file__", str(dashboard / "build_data.py"))
    monkeypatch.setattr(build_data, "build", lambda root, release_plan: deepcopy(raw))
    monkeypatch.setattr(build_data, "attach_overview", lambda root, data: None)
    monkeypatch.setattr(sys, "argv", ["build_data.py", "--repo", str(project)])
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    before = (project / "VERSION").read_bytes()
    assert build_data.main() == 0
    safe = json.loads((dashboard / "data.json").read_text())
    html = template.read_text()
    embedded = re.search(r"const SNAPSHOT = (.*?);\n\s*/\* SNAPSHOT:END", html, re.S)
    assert json.loads(embedded.group(1)) == safe
    for path in dashboard.rglob("*"):
        if path.is_file():
            assert_no_canaries(path.read_text())  # весь публикуемый fixture, comments/metadata включены
    private = project / ".git/ai-ops/owner-dashboard.json"
    private_page = private.with_suffix(".local.html")
    assert json.loads(private.read_text()) == raw
    assert all(value in private_page.read_text() for value in CANARIES)
    assert private.stat().st_mode & 0o777 == 0o600
    assert private_page.stat().st_mode & 0o777 == 0o600
    assert private.parent.stat().st_mode & 0o777 == 0o700
    assert (project / "VERSION").read_bytes() == before
    assert not private.is_relative_to(dashboard) and not private_page.is_relative_to(dashboard)


def test_failed_private_preservation_does_not_replace_public_files(tmp_path, monkeypatch):
    (tmp_path / "VERSION").write_text("4.22.1\n")
    template = tmp_path / "index.html"
    template.write_text("existing public bytes")
    monkeypatch.setattr(build_data, "__file__", str(tmp_path / "build_data.py"))
    monkeypatch.setattr(build_data, "build", lambda root, release_plan: owner_data())
    monkeypatch.setattr(build_data, "attach_overview", lambda *args: None)
    def failure(*args):
        raise OSError("synthetic private storage failure")
    monkeypatch.setattr(public_snapshot, "save_owner_snapshot", failure)
    monkeypatch.setattr(sys, "argv", ["build_data.py", "--repo", str(tmp_path)])
    with pytest.raises(OSError, match="synthetic private storage"):
        build_data.main()
    assert template.read_text() == "existing public bytes"
    assert not (tmp_path / "data.json").exists()
