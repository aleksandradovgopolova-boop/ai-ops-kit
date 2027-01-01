"""Normal run startup must admit ownership before mutable task metadata; no providers."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import socket
import subprocess

import pytest

from ai_ops_kit.engine import ai_ops_run
from ai_ops_kit.lifecycle import active_work, workitem


pytestmark = pytest.mark.unit
FID = "ownership-start"
FIRST = "session:first-owner"


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    for key in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
        import os
        monkeypatch.setenv(key, os.devnull)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "")
    monkeypatch.setenv("AI_OPS_PROVIDER_AUTORESOLVE", "0")

    def git(*args):
        subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", *args],
                       check=True, capture_output=True, timeout=10)

    git("init", "-q", "-b", "main")
    (root / "README.md").write_text("fixture\n")
    git("add", "README.md")
    git("commit", "-qm", "baseline")
    git("switch", "-q", "-c", f"feature/{FID}")
    (root / "example.txt").write_text("unmerged fixture\n")
    git("add", "example.txt")
    git("commit", "-qm", "change")
    real_run = subprocess.run

    def local_git_only(cmd, *args, **kwargs):
        assert isinstance(cmd, (list, tuple)) and Path(str(cmd[0])).name == "git"
        assert not kwargs.get("shell")
        assert not any(x in cmd for x in ("push", "fetch", "pull", "clone", "ls-remote"))
        return real_run(cmd, *args, **kwargs)

    def no_network(*args, **kwargs):
        raise AssertionError("network forbidden in startup test")

    monkeypatch.setattr(subprocess, "run", local_git_only)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    return root


def run(root, text="first objective", session=FIRST, **kw):
    return ai_ops_run.run(text, {"task_type": "QUICK", "affected_areas": ["docs"]}, root,
                          feature=FID, session=session, engine="controller", execute=False, **kw)


def claim_path(root):
    return active_work._canonical_path(root / ".ai/runtime/active-work.yaml", root)


def claims(root):
    return active_work.load(claim_path(root))["active"]


def metadata(root):
    directory = root / "features" / FID
    return {p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in directory.rglob("*") if p.is_file()}


def local_pipeline(monkeypatch):
    def no_models(ctx):
        ctx.writer_model, ctx.model_resolution = None, {}
        return None

    monkeypatch.setattr(ai_ops_run, "_resolve_models", no_models)
    monkeypatch.setattr(ai_ops_run, "_build_run_proposers", lambda *args: None)


def engineering(root):
    return ai_ops_run.run("engineering objective requiring specification",
                          {"task_type": "ENGINEERING", "affected_areas": ["docs"]}, root,
                          feature=FID, session=FIRST, engine="pipeline", execute=False, provider_name="mock")


def test_normal_start_owns_claim_before_first_workitem_write(project, monkeypatch):
    start = workitem.start
    observed = []

    def inspect(*args, **kwargs):
        row = next(w for w in claims(project) if w["id"] == FID)
        assert row["owner_session"] == FIRST and row.get("controller_attempt")
        observed.append(row["controller_attempt"])
        return start(*args, **kwargs)

    monkeypatch.setattr(workitem, "start", inspect)
    result = run(project)
    assert result["status"] == "planned" and len(observed) == 1
    assert {"workitem.yaml", "run-plan.yaml", "run-report.json"} <= metadata(project).keys()
    assert claims(project)[0]["controller_attempt"] == observed[0]


def test_refused_second_owner_preserves_all_feature_bytes_and_first_claim(project):
    assert run(project)["status"] == "planned"
    before, owner = metadata(project), claim_path(project).read_bytes()
    assert "workitem.yaml" in before and claims(project)[0]["owner_session"] == FIRST
    result = run(project, "second objective", "session:second-owner")
    assert result["status"] == "blocked" and result["blocked_by"] == "active-work"
    assert metadata(project) == before
    assert claim_path(project).read_bytes() == owner


@pytest.mark.parametrize("error_type", [OSError, KeyboardInterrupt])
def test_workitem_exception_releases_only_own_new_reservation(project, monkeypatch, error_type):
    def fail(*args, **kwargs):
        assert claims(project)[0]["owner_session"] == FIRST
        raise error_type("synthetic workitem failure")

    monkeypatch.setattr(workitem, "start", fail)
    with pytest.raises(error_type, match="synthetic workitem failure"):
        run(project)
    assert not any(w["id"] == FID for w in claims(project))
    assert metadata(project) == {}


def test_failed_same_owner_start_restores_previous_claim_and_metadata(project, monkeypatch):
    assert run(project)["status"] == "planned"
    before, owner = metadata(project), claims(project)
    write = ai_ops_run._ls.durable_write

    def fail_plan(path, *args, **kwargs):
        if Path(path).name == "run-plan.yaml":
            return {"ok": False, "error": "synthetic plan failure"}
        return write(path, *args, **kwargs)

    monkeypatch.setattr(ai_ops_run._ls, "durable_write", fail_plan)
    result = run(project, "changed objective")
    assert result["status"] == "error"
    assert claims(project) == owner
    assert metadata(project) == before


@pytest.mark.parametrize("replacement", [False, True])
def test_failure_cleanup_preserves_unrelated_or_replaced_claim(project, monkeypatch, replacement):
    def change_registry_then_fail(*args, **kwargs):
        path = claim_path(project)
        data = active_work.load(path)
        current = next(w for w in data["active"] if w["id"] == FID)
        if replacement:
            current.update(owner_session="session:replacement", controller_attempt="replacement-generation")
        else:
            data["active"].append(dict(current, id="unrelated", branch="feature/unrelated",
                                        owner_session="session:unrelated", controller_attempt="unrelated-generation"))
        active_work.save(path, data)
        raise OSError("synthetic initialization failure after registry changed")

    monkeypatch.setattr(workitem, "start", change_registry_then_fail)
    with pytest.raises(OSError, match="synthetic initialization failure"):
        run(project)
    if replacement:
        assert next(w for w in claims(project) if w["id"] == FID)["owner_session"] == "session:replacement"
    else:
        assert not any(w["id"] == FID for w in claims(project))
        assert next(w for w in claims(project) if w["id"] == "unrelated")["owner_session"] == "session:unrelated"


def test_partial_registration_failure_never_starts_metadata(project, monkeypatch):
    def fail_projection(*args, **kwargs):
        raise OSError("synthetic legacy projection failure")

    monkeypatch.setattr(active_work, "_project_claim", fail_projection)
    with pytest.raises(OSError, match="synthetic legacy projection failure"):
        run(project)
    assert not any(w["id"] == FID for w in claims(project))
    assert metadata(project) == {}


def test_pipeline_foreign_owner_refused_before_lifecycle_and_reconciliation(project, monkeypatch):
    assert run(project)["status"] == "planned"
    before = metadata(project)
    reconciliation = []

    local_pipeline(monkeypatch)
    monkeypatch.setattr(ai_ops_run, "_reconcile_pending_delivery", lambda *args: reconciliation.append(True))

    def forbidden_compile(*args, **kwargs):
        raise AssertionError("foreign owner must be refused before context writes")

    monkeypatch.setattr(ai_ops_run, "_compile_context_artifacts", forbidden_compile)
    result = ai_ops_run.run("foreign pipeline objective", {"task_type": "QUICK", "affected_areas": ["docs"]},
                           project, feature=FID, session="session:foreign", engine="pipeline",
                           execute=False, provider_name="mock")
    assert result["status"] == "blocked" and result["blocked_by"] == "active-work"
    assert metadata(project) == before and reconciliation == []


def test_failed_planned_report_releases_own_claim_and_metadata(project, monkeypatch):
    write = ai_ops_run._ls.durable_write_json

    def fail_report(path, *args, **kwargs):
        if Path(path).name == "run-report.json":
            return {"ok": False, "error": "synthetic report failure"}
        return write(path, *args, **kwargs)

    monkeypatch.setattr(ai_ops_run._ls, "durable_write_json", fail_report)
    result = run(project)
    assert result["status"] == "error" and result.get("lifecycle_errors")
    assert not any(w["id"] == FID for w in claims(project))
    assert metadata(project) == {}


def test_failed_claim_storage_never_starts_metadata(project, monkeypatch):
    save = active_work.save
    injected = []

    def fail_once(path, data):
        if not injected:
            injected.append(True)
            raise active_work.ActiveWorkCorrupt("synthetic claim storage failure")
        return save(path, data)

    monkeypatch.setattr(active_work, "save", fail_once)
    with pytest.raises(active_work.ActiveWorkCorrupt, match="synthetic claim storage failure"):
        run(project)
    assert injected and not any(w["id"] == FID for w in claims(project))
    assert metadata(project) == {}


def test_pipeline_failed_explicit_takeover_restores_prior_owner_and_metadata(project, monkeypatch):
    assert run(project)["status"] == "planned"
    before, owner = metadata(project), claims(project)

    write = ai_ops_run._ls.durable_write
    admitted = []

    def fail_plan(path, *args, **kwargs):
        if Path(path).name == "run-plan.yaml":
            row = next(w for w in claims(project) if w["id"] == FID)
            assert row["owner_session"] == "session:takeover"
            assert row["taken_over_from"]["owner_session"] == FIRST
            admitted.append(True)
            return {"ok": False, "error": "synthetic takeover initialization failure"}
        return write(path, *args, **kwargs)

    local_pipeline(monkeypatch)
    monkeypatch.setattr(ai_ops_run._ls, "durable_write", fail_plan)
    result = ai_ops_run.run("explicit takeover objective", {"task_type": "QUICK", "affected_areas": ["docs"]},
                           project, feature=FID, session="session:takeover", engine="pipeline",
                           execute=False, provider_name="mock", takeover=True, takeover_reason="synthetic test")
    assert result["status"] == "error" and admitted
    assert claims(project) == owner and metadata(project) == before


def test_failed_published_start_restores_previous_carrier_bytes(project, monkeypatch):
    (project / ".ai-ops.yaml").write_text("team_coordination:\n  publish: true\n")
    assert run(project)["status"] == "planned"
    before, owner = metadata(project), claims(project)
    published = {p.name: p.read_bytes() for p in (project / ".ai/claims").glob("*.yaml")}
    copies_dir = active_work.copies_claims_dir(project)
    copies = {p.name: p.read_bytes() for p in copies_dir.glob("*.yaml")}
    assert published and copies
    write = ai_ops_run._ls.durable_write

    def fail_plan(path, *args, **kwargs):
        if Path(path).name == "run-plan.yaml":
            return {"ok": False, "error": "synthetic published start failure"}
        return write(path, *args, **kwargs)

    monkeypatch.setattr(ai_ops_run._ls, "durable_write", fail_plan)
    assert run(project, "new objective")["status"] == "error"
    assert claims(project) == owner and metadata(project) == before
    assert {p.name: p.read_bytes() for p in (project / ".ai/claims").glob("*.yaml")} == published
    assert {p.name: p.read_bytes() for p in copies_dir.glob("*.yaml")} == copies


def test_failure_after_journal_append_restores_consistent_journal_and_head(project, monkeypatch):
    assert run(project)["status"] == "planned"
    journal = project / "features" / FID / "lifecycle-journal.jsonl"
    assert ai_ops_run._ls.journal_append(journal, {"kind": "prior-event"})["ok"]
    before, owner = metadata(project), claims(project)
    head_before = Path(str(journal) + ".head").read_bytes()
    journal_before = journal.read_bytes()
    appended = []
    local_pipeline(monkeypatch)

    def fail_after_append(*args, **kwargs):
        assert ai_ops_run._ls.journal_read(journal)["ok"]
        assert journal.read_bytes() != journal_before
        assert Path(str(journal) + ".head").read_bytes() != head_before
        appended.append(True)
        raise OSError("synthetic failure after journal append")

    monkeypatch.setattr(ai_ops_run, "_compile_context_artifacts", fail_after_append)
    with pytest.raises(OSError, match="synthetic failure after journal append"):
        engineering(project)
    assert appended and ai_ops_run._ls.journal_read(journal)["ok"]
    assert metadata(project) == before and claims(project) == owner


@pytest.mark.parametrize("prior", [False, True])
def test_real_blocked_preflight_keeps_current_durable_outcome_and_paused_attempt(project, monkeypatch, prior):
    old_attempt = None
    if prior:
        assert run(project)["status"] == "planned"
        old_attempt = claims(project)[0]["controller_attempt"]
        assert ai_ops_run._ls.journal_append(project / "features" / FID / "lifecycle-journal.jsonl",
                                            {"kind": "prior-event"})["ok"]
    local_pipeline(monkeypatch)
    result = engineering(project)
    assert result["status"] == "blocked" and result["overall_status"] == "blocked-preflight"
    assert not result["ready_for_pr"] and result["commit"]["sha"] is None
    current = json.loads((project / "features" / FID / "run-report.json").read_text())
    assert current["overall_status"] == result["overall_status"]
    assert current["preflight"] == result["preflight"]
    assert all((project / p).is_file() for p in result["lifecycle"].values())
    assert ai_ops_run._ls.journal_read(project / "features" / FID / "lifecycle-journal.jsonl")["ok"]
    row = next(w for w in claims(project) if w["id"] == FID)
    assert row["owner_session"] == FIRST and row["status"] == "blocked"
    assert row["controller_attempt"] and row["controller_attempt"] != old_attempt


def test_stale_existing_report_does_not_make_failed_preflight_persistence_a_durable_outcome(project, monkeypatch):
    assert run(project)["status"] == "planned"
    before, owner = metadata(project), claims(project)
    local_pipeline(monkeypatch)
    write = ai_ops_run._ls.durable_write_json

    def fail_current_report(path, *args, **kwargs):
        if Path(path).name == "run-report.json":
            return {"ok": False, "error": "synthetic current preflight report not persisted"}
        return write(path, *args, **kwargs)

    monkeypatch.setattr(ai_ops_run._ls, "durable_write_json", fail_current_report)
    result = engineering(project)
    assert result["status"] == "error" and not result["ready_for_pr"]
    current = json.loads((project / "features" / FID / "run-report.json").read_text())
    assert current["status"] == "planned" and claims(project) == owner
    assert {p: digest for p, digest in metadata(project).items() if not p.endswith(".lock")} == before


def without_fcntl(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def unavailable(name, *args, **kwargs):
        if name == "fcntl":
            raise ImportError("synthetic legacy platform without fcntl")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", unavailable)


def test_no_fcntl_existing_journal_allows_sequential_start(project, monkeypatch):
    assert run(project)["status"] == "planned"
    journal = project / "features" / FID / "lifecycle-journal.jsonl"
    assert ai_ops_run._ls.journal_append(journal, {"kind": "prior-event"})["ok"]
    before = journal.read_bytes(), Path(str(journal) + ".head").read_bytes()
    old_attempt = claims(project)[0]["controller_attempt"]
    without_fcntl(monkeypatch)
    result = run(project, "new sequential objective")
    assert result["status"] == "planned"
    assert claims(project)[0]["controller_attempt"] != old_attempt
    saved = ai_ops_run._ls.load_guarded(project / "features" / FID / "workitem.yaml")
    assert saved["state"] == "ok" and saved["data"]["task"] == "new sequential objective"
    assert (journal.read_bytes(), Path(str(journal) + ".head").read_bytes()) == before
    assert ai_ops_run._ls.journal_read(journal)["ok"]


def test_no_fcntl_failed_start_restores_journal_head_and_claim(project, monkeypatch):
    assert run(project)["status"] == "planned"
    journal = project / "features" / FID / "lifecycle-journal.jsonl"
    assert ai_ops_run._ls.journal_append(journal, {"kind": "prior-event"})["ok"]
    before, owner = metadata(project), claims(project)
    previous = journal.read_bytes()
    local_pipeline(monkeypatch)
    without_fcntl(monkeypatch)
    appended = []

    def fail_after_append(*args, **kwargs):
        assert journal.read_bytes() != previous
        assert ai_ops_run._ls.journal_read(journal)["ok"]
        appended.append(True)
        raise OSError("synthetic legacy startup failure")

    monkeypatch.setattr(ai_ops_run, "_compile_context_artifacts", fail_after_append)
    with pytest.raises(OSError, match="synthetic legacy startup failure"):
        engineering(project)
    assert appended and metadata(project) == before and claims(project) == owner
    assert ai_ops_run._ls.journal_read(journal)["ok"]


def test_posix_journal_lock_error_refuses_before_metadata(project, monkeypatch):
    import os
    fcntl = pytest.importorskip("fcntl", reason="POSIX journal lock failure contract")
    assert run(project)["status"] == "planned"
    journal = project / "features" / FID / "lifecycle-journal.jsonl"
    assert ai_ops_run._ls.journal_append(journal, {"kind": "prior-event"})["ok"]
    before, owner = metadata(project), claims(project)
    real_lock = fcntl.flock
    blocked = []
    journal_lock_stat = Path(str(journal) + ".lock").stat()

    def unavailable(fd, operation):
        current = os.fstat(fd)
        if (current.st_ino, current.st_dev) == (journal_lock_stat.st_ino, journal_lock_stat.st_dev):
            blocked.append(operation)
            raise OSError("synthetic POSIX journal lock failure")
        return real_lock(fd, operation)

    monkeypatch.setattr(fcntl, "flock", unavailable)
    with pytest.raises(OSError, match="synthetic POSIX journal lock failure"):
        run(project, "must not overwrite objective")
    assert blocked and metadata(project) == before and claims(project) == owner
