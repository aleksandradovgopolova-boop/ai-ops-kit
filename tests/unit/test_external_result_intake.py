"""Явное операторское решение после реального внешнего audit, не импорт отчёта."""
import json
import hashlib
import shutil
import subprocess
import sys

import pytest
from ai_ops_kit.cli import result_audit
from ai_ops_kit.planning import delivery_plan
from test_external_result_audit_behavior import KIT, _inventory, _produce, _seal

PLAN = """# owner comment stays
schema_version: 1
kind: delivery-plan
goals:
  - id: product
    title: Product
    outcome:
      delivered: false
work:
  - id: existing
    title: Existing
    type: engineering
    status: todo
    owner_role: engineer
"""


@pytest.fixture
def packet(tmp_path):
    return _produce(tmp_path, reverse=True, plan_text=PLAN)


def _arguments(packet):
    evidence, verification, digest = _seal(packet)
    return [str(packet["root"]), "--requirements", str(packet["requirements"]),
            "--base", packet["base"], "--head", packet["head"], "--evidence", str(evidence),
            "--verification", str(verification), "--operator-review-sha256", digest,
            "--writer-session", "writer-fixture", "--json"]


def _cli(packet, *extra):
    argv = _arguments(packet)
    run = subprocess.run([sys.executable, "-B", str(KIT / "installer/ai_ops.py"),
                          "audit", "result", *argv[1:], *extra], cwd=packet["root"],
                         capture_output=True, text=True, timeout=20)
    return run, json.loads(run.stdout) if run.stdout else None


def _candidate(packet):
    run, report = _cli(packet)
    assert run.returncode == 1, run.stderr
    return report["candidate_preview"][0]["id"]


def test_explicit_selection_is_read_only_without_apply(packet):
    cid = _candidate(packet)
    before = _inventory(packet["root"].parent)
    run, report = _cli(packet, "--accept-candidate", cid)
    assert run.returncode == 1, run.stderr
    assert not report["candidate_intake"]["applied"]
    assert len(report["candidate_intake"]["to_add"]) == 1
    assert before == _inventory(packet["root"].parent)


def test_apply_changes_only_plan_and_preserves_trace_then_replay_is_dry(packet):
    cid = _candidate(packet)
    before = _inventory(packet["root"])
    run, report = _cli(packet, "--accept-candidate", cid, "--apply")
    assert run.returncode == 1, run.stderr
    assert report["candidate_intake"]["applied"] and not report["ready"]
    assert report["candidate_intake"]["audit_snapshot_scope"] == "before_plan_write"
    after = _inventory(packet["root"])
    assert {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)} == {"planning/plan.yaml"}
    plan = delivery_plan.load(packet["root"])
    assert not delivery_plan.validate(plan)["errors"]
    item = plan["work"][-1]
    assert item["id"] == cid.removeprefix("cand-") and item["status"] == "todo"
    trace = item["audit_evidence"]
    assert trace["local_scope_sha256"] == report["local_scope_sha256"]
    assert trace["requirements_sha256"] == packet["review"]["external_audit"]["requirements_sha256"]
    assert trace["criterion_id"] == "REQ-ORDER" and trace["source"] == "check_behavior.py"
    assert trace["review_sha256"] == report["evidence"]["sha256"]
    assert trace["implementation"]["source"] == "filter.py"
    assert trace["verification"] == {"status": "failed", "relevance": "covers", "exit_code": 1}
    assert trace["acceptance"] == {
        "status": "not_accepted",
        "reviewer_sha256": hashlib.sha256(packet["review"]["reviewer"].encode()).hexdigest(),
        "reviewed_at": report["evidence"]["reviewed_at"],
    }
    assert trace["identity_automatically_verified"] is False
    assert trace["log_sha256"] == packet["review"]["criteria"][1]["behavior"]["log"]["sha256"]
    saved = (packet["root"] / "planning/plan.yaml").read_text()
    assert "# owner comment stays" in saved
    assert str(packet["directory"]) not in saved
    assert "command" not in trace and "log_path" not in trace and "project_root" not in trace
    replay, repeated = _cli(packet, "--accept-candidate", cid, "--apply")
    assert replay.returncode == 1, replay.stderr
    assert repeated["evidence"]["binding_status"] == "stale"
    assert repeated["candidate_intake"]["skipped_existing"] == [item["id"]]
    assert not repeated["candidate_intake"]["applied"] and not repeated["candidate_preview"]
    assert after == _inventory(packet["root"])
    assert (packet["directory"] / "calls").read_text() == "2"


def test_work_show_preserves_recorded_chain_without_revalidating_or_executing(packet):
    cid = _candidate(packet)
    run, report = _cli(packet, "--accept-candidate", cid, "--apply")
    assert run.returncode == 1 and report["candidate_intake"]["applied"]
    item = delivery_plan.load(packet["root"])["work"][-1]
    before = _inventory(packet["root"].parent)
    show = subprocess.run([sys.executable, "-B", "-m", "ai_ops_kit.cli.ai_ops_cli", "work",
        "show", item["id"], str(packet["root"]), "--json"], cwd=KIT,
        capture_output=True, text=True, timeout=20)
    assert show.returncode == 0, show.stdout + show.stderr
    view = json.loads(show.stdout)
    trace = view["audit_trace"]
    assert trace["provenance"] == "unverified_plan_record"
    assert trace["freshness"] == "not_revalidated" and trace["verified"] is False
    recorded = trace["recorded"]
    for key in ("criterion_id", "criterion_text", "requirements_sha256", "local_scope_sha256",
                "implementation", "source", "scenario", "verification", "context", "observed_at",
                "verification_sha256", "log_sha256", "acceptance", "review_sha256", "queue_decision"):
        assert recorded[key] == item["audit_evidence"][key]
    assert view["status"] == "todo" and not view["evidence"]
    assert "identity_authority" not in recorded and "identity_automatically_verified" not in recorded
    assert packet["review"]["reviewer"] not in json.dumps(recorded)
    assert before == _inventory(packet["root"].parent)
    assert (packet["directory"] / "calls").read_text() == "2"


@pytest.mark.parametrize("change", ["unknown-id", "untrusted", "writer", "requirements", "ignored-input", "partial", "corrupt-plan"])
def test_uncertain_selection_never_changes_plan(packet, change):
    cid = _candidate(packet)
    args = _arguments(packet)
    if change == "unknown-id":
        cid += "-unknown"
    elif change == "untrusted":
        start = args.index("--verification")
        args = args[:start] + ["--json"]
    elif change == "writer":
        packet["review"]["reviewer"] = "writer-fixture"
        args = _arguments(packet)
    elif change == "requirements":
        packet["requirements"].write_text("- Different criterion\n")
    elif change == "ignored-input":
        (packet["root"] / "local-config.txt").write_text("bypass\n")
    elif change == "partial":
        packet["review"]["criteria"][1]["behavior"]["relevance"] = "partial"
        args = _arguments(packet)
    elif change == "corrupt-plan":
        (packet["root"] / "planning/plan.yaml").write_text("work: [broken\n")
    before = _inventory(packet["root"])
    run = subprocess.run([sys.executable, "-B", str(KIT / "installer/ai_ops.py"), "audit", "result",
                          *args[1:], "--accept-candidate", cid, "--apply"], cwd=packet["root"],
                         capture_output=True, text=True, timeout=20)
    assert run.returncode == 2, run.stdout + run.stderr
    assert "Traceback" not in run.stderr
    assert before == _inventory(packet["root"])
    assert (packet["directory"] / "calls").read_text() == "2"


def test_apply_requires_explicit_id(packet):
    run, report = _cli(packet, "--apply")
    assert run.returncode == 2 and report is None
    assert (packet["root"] / "planning/plan.yaml").read_text() == PLAN


def test_same_git_revision_in_other_root_cannot_receive_work(packet, tmp_path):
    cid = _candidate(packet)
    other = tmp_path / "other-project"
    shutil.copytree(packet["root"], other)
    before = _inventory(tmp_path)
    run, report = _cli({**packet, "root": other}, "--accept-candidate", cid, "--apply")
    assert run.returncode == 2, report
    assert before == _inventory(tmp_path)


def test_mixed_selection_cannot_partially_apply_known_id(packet):
    cid = _candidate(packet)
    before = _inventory(packet["root"])
    run, report = _cli(packet, "--accept-candidate", cid,
                       "--accept-candidate", "cand-unknown", "--apply")
    assert run.returncode == 2 and report["ready"] is False
    assert before == _inventory(packet["root"])


def test_explicit_goal_is_preserved_with_existing_intake(packet):
    cid = _candidate(packet)
    run, report = _cli(packet, "--accept-candidate", cid, "--goal", "product", "--apply")
    assert run.returncode == 1 and report["candidate_intake"]["applied"]
    assert delivery_plan.load(packet["root"])["work"][-1]["goal"] == "product"


@pytest.mark.parametrize("basis", ["missing", "unlocated"])
def test_failed_behavior_can_queue_unknown_implementation_without_fabricated_quote(packet, basis):
    claim = packet["review"]["criteria"][1]
    if basis == "missing":
        claim.pop("source")
        claim.pop("quote")
    else:
        claim["quote"] = "__no_such_implementation_quote__"
    cid = _candidate(packet)
    before = _inventory(packet["root"])
    run, report = _cli(packet, "--accept-candidate", cid, "--apply")
    assert run.returncode == 1, run.stdout + run.stderr
    assert report["candidate_intake"]["applied"]
    assert report["criteria"][1]["implementation"]["status"] == "unknown"
    trace = delivery_plan.load(packet["root"])["work"][-1]["audit_evidence"]
    assert trace["implementation"] == {"status": "unknown", "source": None, "quote_sha256": None}
    after = _inventory(packet["root"])
    assert {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)} == {"planning/plan.yaml"}
    assert (packet["directory"] / "calls").read_text() == "2"


def test_input_change_before_write_is_detected_by_fresh_audit(packet, monkeypatch, capsys):
    cid = _candidate(packet)
    original = result_audit.audit
    calls = []
    def change_after_first_read(*args, **kwargs):
        report = original(*args, **kwargs)
        calls.append(report)
        if len(calls) == 1:
            (packet["root"] / "local-config.txt").write_text("bypass\n")
        return report
    monkeypatch.setattr(result_audit, "audit", change_after_first_read)
    code = result_audit.main(_arguments(packet) + ["--accept-candidate", cid, "--apply"])
    assert code == 2 and len(calls) == 2
    assert calls[-1]["evidence"]["binding_status"] == "stale"
    assert (packet["root"] / "planning/plan.yaml").read_text() == PLAN
    assert json.loads(capsys.readouterr().out)["ready"] is False
