"""Внешний audit result: фактический Git-вход и отсутствие исполнения/записи."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from ai_ops_kit.cli import result_audit

KIT = Path(__file__).resolve().parents[2]


def _git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Audit fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "filter.py").write_text("def by_region(items, region):\n    return items\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    base = _git(root, "rev-parse", "HEAD")
    (root / "filter.py").write_text(
        "def by_region(items, region):\n    return [item for item in items if item['region'] == region]\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "filter")
    head = _git(root, "rev-parse", "HEAD")
    requirements = tmp_path / "SpecDelta.yaml"
    requirements.write_text("sections:\n  acceptance_criteria:\n    content: |\n      - Only the selected region remains\n      - Preserve input order\n")
    evidence = tmp_path / "acceptance-result.json"
    claim = {"schema_version": 1, "kind": "acceptance-result", "tested_revision": head,
             "criteria": [{"id": "AC-1", "status": "met", "source": "filter.py",
                           "quote": "return [item for item in items if item['region'] == region]"},
                          {"id": "AC-2", "status": "undetermined", "reason": "not checked"}]}
    evidence.write_text(json.dumps(claim))
    return root, requirements, evidence, base, head


def _audit(project, evidence=True):
    root, requirements, result, base, head = project
    return result_audit.audit(root, requirements, base, head, result if evidence else None)


def _inventory(root):
    found = {}
    for path in root.rglob("*"):
        info = path.lstat()
        key = str(path.relative_to(root))
        if path.is_file():
            found[key] = (stat.S_IMODE(info.st_mode), hashlib.sha256(path.read_bytes()).hexdigest())
        elif path.is_symlink():
            found[key] = ("symlink", os.readlink(path))
    return found


@pytest.fixture
def named_project(project):
    _, requirements, evidence, _, _ = project
    requirements.write_text(json.dumps({"sections": {"acceptance_criteria": [
        {"id": "REQ-FILTER", "text": "Only the selected region remains"},
        {"id": "REQ-ORDER", "text": "Preserve input order"}]}}), encoding="utf-8")
    claim = json.loads(evidence.read_text())
    for row, cid in zip(claim["criteria"], ("REQ-FILTER", "REQ-ORDER")):
        row["id"] = cid
    claim["reviewer"] = "writer"
    evidence.write_text(json.dumps(claim), encoding="utf-8")
    return project


@pytest.mark.parametrize("reverse", [False, True])
def test_named_criteria_cli_preserves_identity_and_project_without_trusting_claims(named_project, tmp_path, reverse):
    root, requirements, evidence, base, head = named_project
    data = json.loads(requirements.read_text())
    if reverse:
        data["sections"]["acceptance_criteria"].reverse()
        requirements.write_text(json.dumps(data), encoding="utf-8")
    witness = tmp_path / "outside-witness"
    witness.write_text("unchanged", encoding="utf-8")
    before = _inventory(tmp_path)
    command = [sys.executable, str(KIT / "installer/ai_ops.py"), "audit", "result",
               "--requirements", str(requirements), "--evidence", str(evidence),
               "--base", base, "--head", head, "--json"]
    run = subprocess.run(command, cwd=root, capture_output=True, text=True,
                         env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=10)
    assert run.returncode == 1, run.stdout + run.stderr
    report = json.loads(run.stdout)
    expected = [row["id"] for row in data["sections"]["acceptance_criteria"]]
    assert [row["id"] for row in report["criteria"]] == expected
    rows = {row["id"]: row for row in report["criteria"]}
    assert rows["REQ-FILTER"]["text"] == "Only the selected region remains"
    assert rows["REQ-FILTER"]["implementation"]["status"] == "located_quote"
    assert rows["REQ-FILTER"]["supplied_claim"] == "met"
    assert rows["REQ-ORDER"]["implementation"]["status"] == "unknown"
    assert rows["REQ-ORDER"]["supplied_claim"] == "undetermined"
    assert all(row["verification"]["status"] == "not_checked" and row["acceptance"]["status"] == "unknown"
               for row in rows.values())
    assert not report["ready"] and not report["executed_project_commands"]
    assert _inventory(tmp_path) == before
    assert not (root / ".ai").exists()


@pytest.mark.parametrize("entry", [
    {"id": "REQ-FILTER", "text": "A second requirement"},
    {"id": "", "text": "A requirement"},
    {"id": None, "text": "A requirement"},
    {"id": 7, "text": "A requirement"},
    {"id": " REQ-SECOND", "text": "A requirement"},
    {"id": "REQ\nSECOND", "text": "A requirement"},
    {"id": "R" * 129, "text": "A requirement"},
    {"id": "REQ-SECOND", "text": "  "},
    {"id": "REQ-SECOND", "text": ["A requirement"]},
    {"id": "REQ-SECOND"},
    {"text": "A requirement without id"},
    "A positional requirement",
])
def test_ambiguous_named_criteria_refuse_without_mutating_inputs(named_project, entry, capsys):
    root, requirements, evidence, base, head = named_project
    data = json.loads(requirements.read_text())
    data["sections"]["acceptance_criteria"][1] = entry
    requirements.write_text(json.dumps(data), encoding="utf-8")
    before = _inventory(requirements.parent)
    code = result_audit.main([str(root), "--requirements", str(requirements), "--evidence", str(evidence),
                              "--base", base, "--head", head, "--json"])
    assert code == 2
    refusal = json.loads(capsys.readouterr().out)
    assert refusal["kind"] == "external-result-audit" and refusal["error"] and not refusal["ready"]
    assert _inventory(requirements.parent) == before


def test_explicit_criteria_keep_existing_count_limit(named_project):
    _, requirements, _, _, _ = named_project
    requirements.write_text(json.dumps({"sections": {"acceptance_criteria": [
        {"id": f"REQ-{index}", "text": "A requirement"} for index in range(201)]}}), encoding="utf-8")
    with pytest.raises(result_audit.AuditInputError, match="больше 200"):
        _audit(named_project, evidence=False)


@pytest.mark.parametrize("record", [
    "id: REQ-FILTER\n      id: REQ-ORDER\n      text: Preserve input order",
    "id: REQ-FILTER\n      text: First requirement\n      text: Replacement requirement",
])
def test_duplicate_yaml_fields_cannot_silently_replace_named_criterion(named_project, record):
    _, requirements, _, _, _ = named_project
    requirements.write_text("sections:\n  acceptance_criteria:\n    - " + record + "\n", encoding="utf-8")
    before = _inventory(requirements.parent)
    with pytest.raises(result_audit.AuditInputError, match="повторный YAML-ключ"):
        _audit(named_project, evidence=False)
    assert _inventory(requirements.parent) == before


def test_reports_real_change_and_grounded_quote_without_inventing_acceptance(project):
    report = _audit(project)
    assert report["changes"] == [{"status": "M", "path": "filter.py"}]
    assert report["criteria"][0]["implementation"]["status"] == "located_quote"
    assert report["criteria"][0]["implementation"]["source"] == "filter.py"
    assert report["criteria"][1]["id"] == "AC-2"
    assert report["evidence"]["provenance"] == "supplied-untrusted"
    assert all(c["verification"]["status"] == "not_checked" for c in report["criteria"])
    assert all(c["acceptance"]["status"] == "unknown" for c in report["criteria"])
    assert report["ready"] is False


def test_real_cli_preserves_bytes_modes_git_and_external_witness(project, tmp_path):
    root, requirements, evidence, base, head = project
    (root / "draft.txt").write_text("untracked input")
    (root / "filter.py").chmod(0o755)
    witness = tmp_path / "outside.txt"
    witness.write_text("unchanged")
    before = _inventory(tmp_path)
    command = [sys.executable, str(KIT / "installer/ai_ops.py"), "audit", "result",
               "--requirements", str(requirements), "--evidence", str(evidence),
               "--base", base, "--head", head, "--json"]
    run = subprocess.run(command, cwd=root, capture_output=True, text=True,
                         env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert run.returncode == 1, run.stdout + run.stderr
    report = json.loads(run.stdout)
    assert report["kind"] == "external-result-audit"
    assert report["dirty"] and report["input_fingerprint"]
    assert report["executed_project_commands"] is False
    assert _inventory(tmp_path) == before
    assert not (root / ".ai").exists()


def test_old_revision_is_stale_even_when_quote_exists(project):
    _, _, evidence, base, _ = project
    data = json.loads(evidence.read_text())
    data["tested_revision"] = base
    evidence.write_text(json.dumps(data))
    report = _audit(project)
    assert report["evidence"]["freshness_hint"] == "stale"
    assert report["criteria"][0]["implementation"]["status"] == "unknown"
    assert report["criteria"][0]["verification"]["status"] == "stale"


def test_passing_irrelevant_test_does_not_prove_requirement(project):
    root, _, evidence, _, _ = project
    (root / "test_irrelevant.py").write_text("def test_green():\n    assert True\n")
    data = json.loads(evidence.read_text())
    data["criteria"][0].update(source="test_irrelevant.py", quote="assert True")
    evidence.write_text(json.dumps(data))
    report = _audit(project)
    assert report["criteria"][0]["implementation"]["status"] == "located_quote"
    assert report["criteria"][0]["verification"]["status"] == "not_checked"
    assert not report["ready"]


def test_missing_judge_and_evidence_are_explicit(project):
    report = _audit(project, evidence=False)
    assert report["evidence"]["provenance"] == "absent"
    assert all(c["acceptance"]["status"] == "unknown" and c["next_action"]
               for c in report["criteria"])


@pytest.mark.parametrize("field,value", [("base", "0" * 40), ("head", "0" * 40),
                                        ("base", "--help"), ("head", "HEAD")])
def test_invalid_or_missing_commit_refuses(project, field, value):
    root, req, evidence, base, head = project
    args = {"root": root, "requirements": req, "evidence": evidence, "base": base, "head": head}
    args[field] = value
    with pytest.raises(result_audit.AuditInputError):
        result_audit.audit(**args)


def test_existing_noncurrent_head_refuses(project):
    root, req, evidence, base, _ = project
    with pytest.raises(result_audit.AuditInputError, match="текущим HEAD"):
        result_audit.audit(root, req, base, base, evidence)


def test_foreign_source_refuses_without_reading_it(project, tmp_path):
    _, _, evidence, _, _ = project
    outside = tmp_path / "outside.py"
    outside.write_text("return [item for item in items if item['region'] == region]")
    data = json.loads(evidence.read_text())
    data["criteria"][0]["source"] = "../outside.py"
    evidence.write_text(json.dumps(data))
    with pytest.raises(result_audit.AuditInputError, match="source"):
        _audit(project)


def test_symlink_source_refuses(project, tmp_path):
    root, _, _, _, _ = project
    outside = tmp_path / "outside.py"
    outside.write_text("outside")
    (root / "filter.py").unlink()
    try:
        (root / "filter.py").symlink_to(outside)
    except OSError:
        pytest.skip("symlink is not available")
    with pytest.raises(result_audit.AuditInputError, match="symlink"):
        _audit(project)


def test_inputs_changing_during_read_refuse(project, monkeypatch):
    root = project[0]
    original = result_audit._row
    def alter(*args):
        (root / "filter.py").write_text("changed while inspecting")
        return original(*args)
    monkeypatch.setattr(result_audit, "_row", alter)
    with pytest.raises(result_audit.AuditInputError, match="изменился"):
        _audit(project)


def test_git_external_diff_and_fsmonitor_do_not_run(project, tmp_path):
    root, requirements, evidence, base, head = project
    witness = tmp_path / "executed"
    script = tmp_path / "trap.sh"
    script.write_text(f"#!/bin/sh\nprintf bad > '{witness}'\n")
    script.chmod(0o755)
    _git(root, "config", "diff.external", str(script))
    _git(root, "config", "core.fsmonitor", str(script))
    assert (root / ".git/config").is_file()
    report = result_audit.audit(root, requirements, base, head, evidence)
    assert report["changes"] and not witness.exists()


def test_missing_criterion_and_invented_quote_are_not_ready(project):
    _, _, evidence, _, _ = project
    data = json.loads(evidence.read_text())
    data["criteria"].pop()
    evidence.write_text(json.dumps(data))
    with pytest.raises(result_audit.AuditInputError, match="нет вердикта"):
        _audit(project)


def test_unknown_requirement_does_not_become_implemented(project):
    _, _, evidence, _, _ = project
    data = json.loads(evidence.read_text())
    data["criteria"][0]["quote"] = "invented exact implementation"
    evidence.write_text(json.dumps(data))
    report = _audit(project)
    assert report["criteria"][0]["implementation"]["status"] == "unknown"
    assert report["criteria"][0]["acceptance"]["status"] == "unknown"


def test_recursive_criteria_alias_is_refused(project):
    requirements = project[1]
    requirements.write_text("sections:\n  acceptance_criteria: &a [*a]\n")
    with pytest.raises(result_audit.AuditInputError, match="aliases"):
        _audit(project)


def test_changed_artifact_hash_is_stale(project):
    _, _, evidence, _, _ = project
    data = json.loads(evidence.read_text())
    data["artifact_hashes"] = {"filter.py": "0" * 64}
    evidence.write_text(json.dumps(data))
    report = _audit(project)
    assert report["evidence"]["freshness_hint"] == "stale"


def test_whole_analysis_never_dispatches_project_commands(project, monkeypatch):
    actual = result_audit.subprocess.run
    calls = []
    def guarded(argv, *args, **kwargs):
        calls.append(argv)
        assert argv[0] == "git"
        assert "-c" in argv and "core.fsmonitor=false" in argv
        return actual(argv, *args, **kwargs)
    monkeypatch.setattr(result_audit.subprocess, "run", guarded)
    assert _audit(project)["executed_project_commands"] is False
    assert calls


def test_excessive_criteria_refuse_before_processing_claims(project, tmp_path):
    root, _, _, base, head = project
    requirements = tmp_path / "many.md"
    requirements.write_text("- A criterion\n" * 201)
    with pytest.raises(result_audit.AuditInputError, match="критериев"):
        result_audit.audit(root, requirements, base, head)


def test_actual_opened_size_is_checked_even_if_prior_metadata_was_small(tmp_path, monkeypatch):
    path = tmp_path / "grew.txt"
    path.write_bytes(b"a" * 100)
    actual = Path.lstat
    def before_growth(self):
        info = actual(self)
        if self == path:
            fields = list(info)
            fields[6] = 1
            return os.stat_result(fields)
        return info
    monkeypatch.setattr(Path, "lstat", before_growth)
    monkeypatch.setattr(result_audit, "MAX_BYTES", 10)
    with pytest.raises(result_audit.AuditInputError, match="размер"):
        result_audit._read(path)


@pytest.mark.skipif(os.name != "posix", reason="POSIX trap script, portable CLI checked separately")
def test_dirty_file_never_executes_git_clean_filter(project, tmp_path):
    root, requirements, evidence, _, _ = project
    witness = tmp_path / "clean-executed"
    script = tmp_path / "clean.sh"
    script.write_text(f"#!/bin/sh\nprintf executed > '{witness}'\ncat\n")
    script.chmod(0o755)
    (root / ".gitattributes").write_text("impl.txt filter=trap\n")
    (root / "impl.txt").write_text("implementation original\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "filter fixture")
    head = _git(root, "rev-parse", "HEAD")
    _git(root, "config", "filter.trap.clean", str(script))
    (root / "impl.txt").write_text("implementation modified\n")
    os.utime(root / "impl.txt", (1_000_000_000, 1_000_000_000))
    _git(root, "status", "--porcelain")
    assert witness.read_text() == "executed"  # доказанный опасный путь, не пустой trap
    witness.unlink()
    report = result_audit.audit(root, requirements, head, head, evidence)
    assert report["dirty"] is True
    assert not witness.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX ext helper trap")
def test_missing_partial_clone_object_never_starts_remote_helper(project, tmp_path, monkeypatch):
    root, requirements, _, _, head = project
    witness = tmp_path / "fetch-executed"
    script = tmp_path / "fetch.sh"
    script.write_text(f"#!/bin/sh\nprintf fetched > '{witness}'\nexit 1\n")
    script.chmod(0o755)
    _git(root, "config", "extensions.partialClone", "origin")
    _git(root, "config", "remote.origin.url", f"ext::{script}")
    _git(root, "config", "remote.origin.promisor", "true")
    _git(root, "config", "protocol.ext.allow", "always")
    missing = "f" * 40
    control = subprocess.run(["git", "-C", str(root), "cat-file", "-e", missing + "^{commit}"],
                             capture_output=True, timeout=10,
                             env={k: v for k, v in os.environ.items()
                                  if k not in ("GIT_NO_LAZY_FETCH", "GIT_ALLOW_PROTOCOL")})
    assert control.returncode and witness.read_text() == "fetched"
    witness.unlink()
    with pytest.raises(result_audit.AuditInputError):
        result_audit.audit(root, requirements, missing, head)
    assert not witness.exists()
    actual = result_audit.subprocess.run
    def without_new_lazy_fetch_flag(argv, *args, **kwargs):
        kwargs["env"] = {k: v for k, v in kwargs["env"].items() if k != "GIT_NO_LAZY_FETCH"}
        return actual(argv, *args, **kwargs)
    monkeypatch.setattr(result_audit.subprocess, "run", without_new_lazy_fetch_flag)
    with pytest.raises(result_audit.AuditInputError):
        result_audit.audit(root, requirements, missing, head)
    assert not witness.exists()  # whitelist запрещает transport даже без нового Git-флага


def test_malformed_status_returns_json_refusal(project, capsys):
    root, requirements, evidence, base, head = project
    data = json.loads(evidence.read_text())
    data["criteria"][0]["status"] = []
    evidence.write_text(json.dumps(data))
    code = result_audit.main([str(root), "--requirements", str(requirements), "--evidence",
                              str(evidence), "--base", base, "--head", head, "--json"])
    assert code == 2
    assert json.loads(capsys.readouterr().out)["ready"] is False


def test_source_outside_snapshot_never_uses_alias_or_symlink(project):
    root, _, evidence, _, _ = project
    (root / ".gitignore").write_text("ignored-*\n")
    (root / "ignored-real.txt").write_text("hidden quote in ignored file")
    try:
        (root / "ignored-link.txt").symlink_to("ignored-real.txt")
    except OSError:
        pytest.skip("symlinks unavailable")
    data = json.loads(evidence.read_text())
    data["criteria"][0].update(source="b/ignored-link.txt", quote="hidden quote in ignored file")
    evidence.write_text(json.dumps(data))
    with pytest.raises(result_audit.AuditInputError, match="опись"):
        _audit(project)


def test_external_installer_never_imports_project_managed_package(project, tmp_path):
    root = project[0]
    witness = tmp_path / "imported-project-code"
    package = root / ".ai/managed/ai_ops_kit"
    (package / "cli").mkdir(parents=True)
    (package / "__init__.py").write_text(
        f"from pathlib import Path\nPath({str(witness)!r}).write_text('imported')\n")
    (package / "cli/__init__.py").write_text("")
    (package / "cli/result_audit.py").write_text("def main(args):\n    print('HIJACKED')\n    return 7\n")
    run = subprocess.run([sys.executable, str(KIT / "installer/ai_ops.py"), "audit", "result", "--help"],
                         cwd=root, capture_output=True, text=True,
                         env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert run.returncode == 0, run.stdout + run.stderr
    assert "HIJACKED" not in run.stdout
    assert not witness.exists()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO race is POSIX-specific")
def test_fifo_replacing_regular_leaf_refuses_without_waiting_for_writer(tmp_path):
    leaf = tmp_path / "changed-type.txt"
    leaf.write_text("regular before open")
    script = f"""
import os,sys
from pathlib import Path
sys.path.insert(0, {str(KIT)!r})
from ai_ops_kit.cli import result_audit
original = os.open
def change(path, flags):
    Path(path).unlink()
    os.mkfifo(path)
    return original(path, flags)
result_audit.os.open = change
try:
    result_audit._read(Path(sys.argv[1]))
except result_audit.AuditInputError:
    print('refused')
    raise SystemExit(0)
raise SystemExit(1)
"""
    run = subprocess.run([sys.executable, "-c", script, str(leaf)], capture_output=True,
                         text=True, timeout=5, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert stat.S_ISFIFO(leaf.lstat().st_mode)
    assert run.returncode == 0 and "refused" in run.stdout, run.stdout + run.stderr
