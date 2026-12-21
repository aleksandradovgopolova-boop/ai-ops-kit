"""Реальные Git/FS отметки прогресса; fixture не квалифицирует модель или приёмку."""
import copy
import json
from pathlib import Path

import pytest

from test_project_session import project as _project_fixture
import test_project_session_completion as native_setup
from test_project_session import complete_prepared_spec
from ai_ops_kit.cli import project_session as cli
from ai_ops_kit.cli import project_session_completion as completion
from ai_ops_kit.engine import acceptance_verify
from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle.project_session import run_process as actual_run_process
from ai_ops_kit.cli.project_session_completion import finalize as actual_finalize, reconcile as actual_reconcile, response as actual_response


@pytest.fixture
def native(tmp_path, monkeypatch):
    root = _project_fixture.__wrapped__(tmp_path, monkeypatch)
    def full_spec(project, task):
        import yaml
        complete_prepared_spec(project, task)
        path = project / "features" / ("session-" + task["request_id"]) / "spec.yaml"
        spec = yaml.safe_load(path.read_text())
        spec["sections"]["acceptance_criteria"]["content"] = "- Phase A evidence recorded\n- Phase B remains open"
        path.write_text(yaml.safe_dump(spec, allow_unicode=True))
    monkeypatch.setattr(native_setup, "complete_prepared_spec", full_spec)
    task, args = native_setup.start(root, monkeypatch, "codex", task_type="research")
    # Preparation is real; from here checkpoint may read, never execute a worker/model.
    def forbidden(*args, **kwargs):
        pytest.fail("checkpoint invoked execution/completion")
    monkeypatch.setattr(sessions, "run_process", forbidden)
    monkeypatch.setattr(cli, "agent_response", forbidden)
    monkeypatch.setattr(completion, "finalize", forbidden)
    monkeypatch.setattr(completion, "reconcile", forbidden)
    return root, task, args


def inventory(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.parts and not p.name.endswith(".lock")}


def report_fixture(root, task):
    """Контролируемый сохранённый full-scope report, НЕ настоящий judge/model."""
    task = copy.deepcopy(task)
    current = sessions.binding(root, "session-" + task["request_id"])
    scope = completion.scope(task, current)
    _, criteria, problem = acceptance_verify.criteria_from_spec(root, "session-" + task["request_id"])
    assert not problem and criteria
    matrix = {"verified": True, "met_all": False, "criteria": [dict(c, status="met" if i == 0 else "unmet") for i, c in enumerate(criteria)]}
    path = sessions.session_dir(root, "codex", "complete") / (task["request_id"] + ".verification-fixture.json")
    report = {"kind": "current-session-verification", "request_id": task["request_id"], "attempt": "fixture",
              "binding": current, "scope": scope, "files": {"result.py": sessions.digest((root / "result.py").read_bytes())},
              "pipeline": {"acceptance_criteria": matrix}, "ready_for_pr": False}
    sessions.write(path, report)
    task["verification"] = {"phase": "finished", "attempt": "fixture", "binding": current, "scope": scope,
                            "report": path.relative_to(root).as_posix(), "sha256": sessions.digest(path.read_bytes())}
    sessions.write(path.parent / (task["request_id"] + ".json"), task)
    return path, report, task


def test_checkpoint_creates_idempotent_progress_and_preserves_task_claim_gates(native, capsys):
    root, task, args = native
    before = inventory(root)
    assert cli.main(["checkpoint", *args, "--stage", "PhaseA"]) == 1
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    path = root / result["path"]
    assert path.is_file() and json.loads(path.read_text())["stage"] == "PhaseA"
    assert result["accepted"] is False and result["ready"] is False
    assert result["verification_status"] == "pending"
    assert all(c["status"] == "pending" for c in result["acceptance_criteria"]["criteria"])
    assert result["binding"]["head"] == sessions.git(root, "rev-parse", "HEAD")
    assert sessions.load(root, "codex", "complete") == task
    after = inventory(root)
    assert {k: after[k] for k in before} == before
    assert set(after) - set(before) == {result["path"]}
    first = path.stat().st_mtime_ns
    assert cli.main(["checkpoint", *args, "--stage", "PhaseA"]) == 1
    assert path.stat().st_mtime_ns == first
    assert inventory(root) == after


def test_checkpoint_reports_saved_full_matrix_without_accepting_it(native):
    root, task, _ = native
    path, report, task = report_fixture(root, task)
    result = cli.checkpoint(root, "codex", "complete", "A")
    assert result["verification_status"] == "reported"
    assert result["evidence"] == {"path": path.relative_to(root).as_posix(), "sha256": sessions.digest(path.read_bytes())}
    assert result["acceptance_criteria"] == report["pipeline"]["acceptance_criteria"]
    assert not result["accepted"] and not result["ready"]
    assert sessions.load(root, "codex", "complete") == task


@pytest.mark.parametrize("change", ["source", "head", "artifact"])
def test_changed_result_marks_old_report_stale_without_reusing_statuses(native, change):
    root, task, _ = native
    report_fixture(root, task)
    if change == "artifact":
        (root / "features" / ("session-" + task["request_id"]) / "new-evidence.txt").write_text("new evidence")
    else:
        (root / "result.py").write_text("VALUE = 8\n")
        if change == "head":
            sessions.git(root, "add", "result.py")
            sessions.git(root, "commit", "-qm", "later result")
    before = inventory(root)
    result = cli.checkpoint(root, "codex", "complete")
    assert result["verification_status"] == "stale"
    assert all(c["status"] == "stale" for c in result["acceptance_criteria"]["criteria"])
    assert {k: inventory(root)[k] for k in before} == before


@pytest.mark.parametrize("case", ["report", "foreign", "matrix", "status", "claim", "accepted", "stage", "symlink", "snapshot", "hardlink", "lock-symlink"])
def test_invalid_checkpoint_refuses_without_changing_existing_inputs(native, case):
    root, task, _ = native
    path, report, task = report_fixture(root, task)
    if case == "report":
        path.write_text(path.read_text() + " ")
    elif case in ("foreign", "matrix", "status"):
        if case == "foreign":
            report["request_id"] = "f" * 32
        elif case == "matrix":
            report["pipeline"]["acceptance_criteria"]["criteria"] = []
        else:
            report["pipeline"]["acceptance_criteria"]["criteria"][0]["status"] = []
        sessions.write(path, report)
        task["verification"]["sha256"] = sessions.digest(path.read_bytes())
        sessions.write(path.parent / (task["request_id"] + ".json"), task)
    elif case in ("claim", "accepted"):
        if case == "claim":
            (path.parent / (task["request_id"] + ".execution-claim")).write_text("foreign outcome")
        else:
            task["status"] = "accepted"
            sessions.write(path.parent / (task["request_id"] + ".json"), task)
    elif case == "symlink":
        target = root / "saved-report.json"
        path.rename(target)
        path.symlink_to(target)
    elif case == "hardlink":
        import os
        os.link(path, root / "report-hardlink")
    elif case == "lock-symlink":
        lock = path.parent / "preparation.lock"
        lock.unlink()
        lock.symlink_to(root / "external-lock")
    elif case == "snapshot":
        result = cli.checkpoint(root, "codex", "complete")
        snapshot = root / result["path"]
        snapshot.write_text("{}")
    before = inventory(root)
    with pytest.raises((ValueError, OSError)):
        cli.checkpoint(root, "codex", "complete", "../escape" if case == "stage" else None)
    assert inventory(root) == before


@pytest.mark.parametrize("options", [["--signals", "{}"], ["--autonomous"], ["--review-digests", "{}"]])
def test_checkpoint_rejects_execution_flags_before_snapshot(native, options):
    root, _, args = native
    before = inventory(root)
    assert cli.main(["checkpoint", *args, *options]) == 2
    assert inventory(root) == before


def test_input_drift_during_checkpoint_refuses_before_snapshot(native, monkeypatch):
    root, _, _ = native
    original = completion.scope
    calls = []
    def drift(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append(1)
        if len(calls) == 1:
            (root / "result.py").write_text("VALUE = 9\n")
        return result
    monkeypatch.setattr(completion, "scope", drift)
    with pytest.raises(ValueError, match="изменились"):
        cli.checkpoint(root, "codex", "complete")
    assert (root / "result.py").read_text() == "VALUE = 9\n"
    assert not list(sessions.session_dir(root, "codex", "complete").glob("*.progress/*.json"))


def test_missing_finished_report_is_pending_without_task_mutation(native):
    root, task, _ = native
    path, _, task = report_fixture(root, task)
    path.unlink()
    result = cli.checkpoint(root, "codex", "complete")
    assert result["verification_status"] == "pending" and result["evidence"] is None
    assert all(c["status"] == "pending" for c in result["acceptance_criteria"]["criteria"])
    assert sessions.load(root, "codex", "complete") == task


def test_non_posix_checkpoint_refuses_before_any_snapshot(native, monkeypatch):
    root, _, _ = native
    before = inventory(root)
    monkeypatch.delattr(cli.os, "O_NOFOLLOW")
    with pytest.raises(ValueError, match="POSIX"):
        cli.checkpoint(root, "codex", "complete")
    assert inventory(root) == before


def test_real_finalize_waiting_for_reviews_records_full_pending_checkpoint(native, monkeypatch, capsys):
    root, _, args = native
    # Exercise the real verification worker; no review/provider result is fabricated.
    with monkeypatch.context() as live:
        live.setattr(sessions, "run_process", actual_run_process)
        live.setattr(cli, "agent_response", actual_response)
        live.setattr(completion, "finalize", actual_finalize)
        live.setattr(completion, "reconcile", actual_reconcile)
        assert cli.main(["finalize", *args]) == 1
    task = sessions.load(root, "codex", "complete")
    path = root / task["verification"]["report"]
    report = json.loads(path.read_text())
    assert task["verification"]["phase"] == "finished"
    assert report["pipeline"] is None and report["missing"]
    assert report["ready_for_pr"] is False
    before = inventory(root)
    assert cli.main(["checkpoint", *args, "--stage", "PhaseA"]) == 1
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["progress_recorded"] is True and result["accepted"] is False and result["ready"] is False
    assert result["verification_status"] == "pending"
    assert result["missing"] == report["missing"]
    assert result["evidence"] == {"path": path.relative_to(root).as_posix(), "sha256": sessions.digest(path.read_bytes())}
    assert [(c["id"], c["status"]) for c in result["acceptance_criteria"]["criteria"]] == [("AC-1", "pending"), ("AC-2", "pending")]
    assert sessions.load(root, "codex", "complete") == task
    after = inventory(root)
    assert {name: after[name] for name in before} == before
    assert set(after) - set(before) == {result["path"]}


@pytest.mark.parametrize("leaf", ["preparation.lock", "requests.lock"])
def test_lock_swap_at_open_refuses_without_creating_external_witness(native, monkeypatch, tmp_path, leaf):
    import os
    root, _, _ = native
    witness = tmp_path / "external-witness"
    actual_open, swapped = os.open, []
    def swap(path, *args, **kwargs):
        if path == leaf and "dir_fd" in kwargs and not swapped:
            swapped.append(True)
            os.unlink(path, dir_fd=kwargs["dir_fd"])
            os.symlink(witness, path, dir_fd=kwargs["dir_fd"])
        return actual_open(path, *args, **kwargs)
    monkeypatch.setattr(os, "open", swap)
    with pytest.raises(OSError):
        cli.checkpoint(root, "codex", "complete")
    assert swapped and not witness.exists()
    assert (sessions.session_dir(root, "codex", "complete") / leaf).is_symlink()
    assert not list(sessions.session_dir(root, "codex", "complete").glob("*.progress/*.json"))


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_shared_posix_lock_refuses_nonprivate_or_nonregular_inode(tmp_path, kind):
    import os
    store = sessions.session_migration_store
    target, path = tmp_path / "target", tmp_path / "lock"
    target.write_text("original")
    if kind == "symlink":
        path.symlink_to(target)
    elif kind == "hardlink":
        os.link(target, path)
    else:
        os.mkfifo(path)
    with pytest.raises((OSError, ValueError)):
        with store.posix_lock(path, exclusive=True, busy="busy"):
            pytest.fail("unsafe lock acquired")
    assert target.read_text() == "original"


def test_shared_posix_lock_preserves_nonblocking_shared_exclusive_protocol(tmp_path):
    store = sessions.session_migration_store
    path = tmp_path / "lock"
    with store.posix_lock(path, exclusive=False, busy="busy"):
        with store.posix_lock(path, exclusive=False, busy="busy"):
            assert path.is_file()
        with pytest.raises(ValueError, match="busy"):
            with store.posix_lock(path, exclusive=True, busy="busy"):
                pytest.fail("exclusive writer bypassed shared lock")
    with store.posix_lock(path, exclusive=True, busy="busy"):
        with pytest.raises(ValueError, match="busy"):
            with store.posix_lock(path, exclusive=False, busy="busy"):
                pytest.fail("reader bypassed exclusive writer")
