"""Критерий об удалённом фрагменте: настоящий collector и внешний CLI, не model qualification."""
import hashlib
import json
from datetime import datetime, timezone
import shlex
import subprocess
import sys

import pytest

from ai_ops_kit.cli import result_audit
from ai_ops_kit.engine import acceptance_verify, tool_broker
from ai_ops_kit.gates import evidence_collector
from ai_ops_kit.planning import delivery_plan
from ai_ops_kit.shared import claim_provenance
from test_external_result_audit import KIT, _git, _inventory, project
from test_external_result_audit_behavior import _audit, _seal, _write
from test_external_result_intake import PLAN, _arguments

SCRIPT = '''import sys, traceback
from pathlib import Path
counter=Path(sys.argv[2])
counter.write_text(str(int(counter.read_text())+1) if counter.exists() else '1')
with Path(sys.argv[1]).open('w',encoding='utf-8') as log:
    try:
        body = Path('settings.py').read_text(encoding='utf-8')
        assert 'legacy_preview' not in body
        assert "theme = 'light'" in body
        print('removal PASS',file=log)
    except Exception:
        print('removal FAIL',file=log)
        traceback.print_exc(file=log)
        raise SystemExit(1)
'''


def _packet(directory, mode="removed"):
    root, requirements, _, _, _ = project.__wrapped__(directory)
    (root / "planning").mkdir()
    (root / "planning/plan.yaml").write_text(PLAN, encoding="utf-8")
    (root / "check_removal.py").write_text(SCRIPT, encoding="utf-8")
    old = "legacy_preview = True\n" if mode in ("removed", "refuted", "regression") else ""
    (root / "settings.py").write_text(old + "theme = 'light'\n", encoding="utf-8")
    if mode == "other-file":
        (root / "other.py").write_text("legacy_preview = True\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "baseline settings")
    base = _git(root, "rev-parse", "HEAD")
    current = ("legacy_preview = True\n" if mode == "refuted" else "")
    current += "theme = 'dark'\n" if mode == "regression" else "theme = 'light'\n"
    (root / "settings.py").write_text(current + "version = 2\n", encoding="utf-8")
    if mode == "other-file":
        (root / "other.py").write_text("enabled = True\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "settings change")
    head = _git(root, "rev-parse", "HEAD")
    _write(requirements, {"sections": {"acceptance_criteria": [{"id": "REQ-REMOVE",
        "text": "Remove legacy_preview from settings.py and preserve the light theme"}]}})
    command = shlex.join([sys.executable, "-I", "-S", "-B", "check_removal.py",
                          str(directory / "removal.log"), str(directory / "calls")])
    contexts = {}
    def context():
        value = claim_provenance.python_context(root, isolated_stdlib=True)
        value["environment"] = claim_provenance.digest(tool_broker.scrub_env())
        contexts[claim_provenance.digest(value)] = value
        return value
    collection = evidence_collector.collect({"stacks": [{"language": "python", "commands": {"test": command}}]},
        root, tool_broker.Policy(level="execution"), broker=tool_broker, verification_context=context)
    run = collection["checks"]["test"]["runs"][0]
    assert run["receipt"]["input_stability"] == "stable"
    assert (directory / "calls").read_text() == "1"
    collection_hash = _write(directory / "collection.json", collection)
    # Review follows collection, including any Git index metadata refresh made by it.
    fingerprint = result_audit._snapshot(root)[1]
    review = {"schema_version": 1, "kind": "acceptance-result", "tested_revision": head,
        "reviewer": "independent-removal-fixture", "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "external_audit": {"root": str(root.resolve()), "base": base, "head": head,
            "requirements_sha256": hashlib.sha256(requirements.read_bytes()).hexdigest(),
            "input_fingerprint": fingerprint, "writer_session": "writer-fixture", "verification_sha256": collection_hash},
        "criteria": [{"id": "REQ-REMOVE", "status": "unmet" if mode == "regression" else "met",
            "source": "settings.py", "quote": "legacy_preview", "evidence": "absent",
            "reason": "Controlled review fixture inspected the complete source and assertions",
            "behavior": {"scenario": "removed-setting-and-theme", "relevance": "covers",
                "reason": "Checks both the absent old setting and preservation of the light theme",
                "source": "check_removal.py", "quote": "assert 'legacy_preview' not in body",
                "check": "test", "run": 0, "command": command, "collector_tree": run["receipt"]["inputs"]["tree"],
                "context": contexts[run["receipt"]["inputs"]["context"]],
                "log": {"path": "removal.log", "sha256": hashlib.sha256((directory / "removal.log").read_bytes()).hexdigest(),
                        "quote": "removal " + ("PASS" if run["ok"] else "FAIL"), "complete": True}}}]}
    return {"root": root, "requirements": requirements, "base": base, "head": head,
            "review": review, "collection": collection, "directory": directory}


@pytest.mark.parametrize("evidence_kind", ["absent", " ABSENT "])
def test_real_removed_content_cli_is_grounded_without_reexecution_or_writes(tmp_path, evidence_kind):
    packet = _packet(tmp_path)
    packet["review"]["criteria"][0]["evidence"] = evidence_kind
    argv = _arguments(packet)
    before = _inventory(tmp_path)
    run = subprocess.run([sys.executable, "-B", str(KIT / "installer/ai_ops.py"), "audit", "result", *argv[1:]],
                         cwd=packet["root"], capture_output=True, text=True, timeout=20)
    assert run.returncode == 1, run.stdout + run.stderr
    report = json.loads(run.stdout)
    row = report["criteria"][0]
    assert row["implementation"]["status"] == "located_absence"
    assert row["implementation"]["grounding"] == "absence-proof"
    assert row["verification"]["status"] == "confirmed" and row["acceptance"]["status"] == "accepted"
    assert not report["ready"] and not report["executed_project_commands"] and not report["candidate_preview"]
    assert before == _inventory(tmp_path) and (tmp_path / "calls").read_text() == "1"


@pytest.mark.parametrize("mode,basis,evidence_kind", [
    ("not-removed", "judge-only", "absent"), ("other-file", "judge-only", "absent"),
    ("refuted", "absence-refuted", "absent"), ("refuted", "absence-refuted", " ABSENT ")])
def test_absence_without_matching_deletion_never_becomes_accepted(tmp_path, mode, basis, evidence_kind):
    packet = _packet(tmp_path, mode)
    packet["review"]["criteria"][0]["evidence"] = evidence_kind
    report = _audit(packet)
    row = report["criteria"][0]
    assert row["implementation"]["status"] == "unknown"
    assert row["implementation"]["grounding"] == basis
    assert row["acceptance"]["status"] != "accepted" and not report["criteria_accepted"]
    assert not report["candidate_preview"]


@pytest.mark.parametrize("change", ["unattested", "partial", "unrelated", "stale", "writer", "digest"])
def test_grounded_removal_does_not_replace_trust_or_full_behavior(tmp_path, change):
    packet = _packet(tmp_path)
    if change in ("partial", "unrelated"):
        packet["review"]["criteria"][0]["behavior"]["relevance"] = change
    if change == "stale":
        (packet["root"] / "settings.py").write_text("theme = 'light'\nversion = 3\n", encoding="utf-8")
    evidence, collection, digest = _seal(packet)
    args = {"verification": collection, "operator_review_sha256": digest, "writer_session": "writer-fixture"}
    if change == "unattested":
        args = {}
    elif change == "writer":
        args["writer_session"] = packet["review"]["reviewer"]
    elif change == "digest":
        args["operator_review_sha256"] = "0" * 64
    before = _inventory(tmp_path)
    if change in ("writer", "digest"):
        with pytest.raises(result_audit.AuditInputError):
            result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence, **args)
    else:
        report = result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence, **args)
        assert report["criteria"][0]["acceptance"]["status"] != "accepted"
        assert not report["criteria_accepted"] and not report["candidate_preview"]
    assert before == _inventory(tmp_path) and (tmp_path / "calls").read_text() == "1"


def test_grounding_uses_bounded_already_read_source(tmp_path, monkeypatch):
    packet = _packet(tmp_path)
    def forbidden(*args, **kwargs):
        raise AssertionError("external audit must not reopen source through the engine reader")
    monkeypatch.setattr(acceptance_verify, "_read_source", forbidden)
    report = _audit(packet)
    assert report["criteria"][0]["implementation"]["grounding"] == "absence-proof"
    assert report["criteria_accepted"]


def test_absence_diff_is_limited_to_explicit_source_files(tmp_path, monkeypatch):
    packet = _packet(tmp_path)
    original = result_audit._git
    patches = []
    def git(root, *args):
        if args[0] == "diff" and "--name-status" not in args:
            patches.append(args)
            assert args[args.index("--") + 1:] == (":(literal)settings.py",)
        return original(root, *args)
    monkeypatch.setattr(result_audit, "_git", git)
    assert _audit(packet)["criteria_accepted"]
    assert len(patches) == 1


def test_failed_preservation_retains_negative_basis_in_existing_intake(tmp_path):
    packet = _packet(tmp_path, "regression")
    report = _audit(packet)
    row = report["criteria"][0]
    assert row["implementation"]["status"] == "located_absence"
    assert row["verification"]["status"] == "failed" and row["acceptance"]["status"] == "not_accepted"
    candidate = report["candidate_preview"][0]
    args = _arguments(packet)
    run = subprocess.run([sys.executable, "-B", str(KIT / "installer/ai_ops.py"), "audit", "result", *args[1:],
        "--accept-candidate", candidate["id"], "--apply"], cwd=packet["root"], capture_output=True, text=True, timeout=20)
    assert run.returncode == 1, run.stdout + run.stderr
    assert json.loads(run.stdout)["candidate_intake"]["applied"]
    trace = delivery_plan.load(packet["root"])["work"][-1]["audit_evidence"]
    assert trace["implementation"]["status"] == "located_absence"
    assert trace["implementation"]["source"] == "settings.py"
    assert trace["verification"]["exit_code"] == 1 and trace["acceptance"]["status"] == "not_accepted"
    assert (tmp_path / "calls").read_text() == "1"
