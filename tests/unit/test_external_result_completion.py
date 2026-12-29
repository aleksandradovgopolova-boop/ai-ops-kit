"""Три критерия: подтверждён, опровергнут, без предоставленной проверки; один intake."""
import copy
import hashlib
import json
import subprocess
import sys

import pytest

from ai_ops_kit.cli import result_audit
from ai_ops_kit.engine import acceptance_verify
from ai_ops_kit.planning import delivery_plan
from test_external_result_audit_behavior import KIT, _audit, _inventory, _packet, _produce, _seal, _write
from test_external_result_intake import PLAN, _arguments, _cli


@pytest.fixture(scope="module")
def observed(tmp_path_factory):
    return _produce(tmp_path_factory.mktemp("completion-observed"), reverse=True, plan_text=PLAN)


def _three(observed, directory):
    packet = _packet(observed, directory)
    requirements = json.loads(packet["requirements"].read_text())
    for item in requirements["sections"]["acceptance_criteria"]:
        item["completed"] = True
    requirements["sections"]["acceptance_criteria"].append(
        {"id": "AC-07", "text": "Empty input produces an empty result", "completed": True})
    packet["review"]["external_audit"]["requirements_sha256"] = _write(packet["requirements"], requirements)
    packet["review"]["external_audit"]["collector_tree"] = packet["collection"]["checks"]["test"]["runs"][0]["receipt"]["inputs"]["tree"]
    packet["review"]["criteria"].append({"id": "AC-07", "status": "undetermined",
        "reason": "No executed scenario for empty input in the supplied collection",
        "follow_up": "verification", "source": "filter.py", "quote": "return list(reversed(filtered))"})
    return packet


@pytest.fixture
def packet(observed, tmp_path):
    return _three(observed, tmp_path)


def test_three_criteria_keep_completion_behavior_and_work_purposes_separate(packet):
    report = _audit(packet)
    assert [r["completion_claim"]["status"] for r in report["criteria"]] == ["supported", "contradicted", "unverified"]
    assert report["completion_claims"] == {"checked": 3, "supported": ["REQ-FILTER"],
        "contradicted": ["REQ-ORDER"], "unverified": ["AC-07"], "scope": "provided_criteria_only", "verdict": "phantom"}
    fix, verify = report["candidate_preview"]
    assert fix["type"] == "engineering" and verify["type"] == "quality" and verify["owner_role"] == "qa"
    assert verify["audit_evidence"]["criterion_id"] == "AC-07"
    assert verify["audit_evidence"]["log_sha256"] is None and verify["audit_evidence"]["source"] is None
    assert "Отсутствие тестов или реализации в проекте не установлено" in verify["rationale"]
    assert verify["status"] == "draft" and not verify["active"] and verify["requires_human_decision"]
    assert not report["ready"] and not report["executed_project_commands"]


def test_absent_observation_without_explicit_review_request_does_not_create_qa_work(packet):
    packet["review"]["criteria"][-1].pop("follow_up")
    packet["review"]["criteria"][-1]["reason"] = "Requires an owner decision about scope"
    report = _audit(packet)
    assert [c["type"] for c in report["candidate_preview"]] == ["engineering"]
    assert report["criteria"][-1]["acceptance"]["status"] == "needs_decision"


def test_unattested_writer_document_cannot_support_completion_or_generate_verification_work(packet):
    evidence, _, _ = _seal(packet)
    report = result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence)
    assert not report["candidate_preview"]
    assert report["completion_claims"]["unverified"] == ["REQ-FILTER", "REQ-ORDER", "AC-07"]
    assert not report["completion_claims"]["supported"] and not report["completion_claims"]["contradicted"]


def test_stale_review_does_not_support_completion_or_create_verification_work(packet):
    packet["review"]["external_audit"]["input_fingerprint"] = "old-scope"
    report = _audit(packet)
    assert report["evidence"]["binding_status"] == "stale"
    assert not report["candidate_preview"] and len(report["completion_claims"]["unverified"]) == 3


def test_verification_request_without_full_tree_binding_remains_unknown(packet):
    packet["review"]["external_audit"].pop("collector_tree")
    report = _audit(packet)
    assert [c["type"] for c in report["candidate_preview"]] == ["engineering"]
    assert report["criteria"][-1]["verification"]["status"] == "not_checked"


def test_changed_ignored_input_stales_request_even_without_any_behavior_mapping(packet):
    for claim in packet["review"]["criteria"]:
        claim.pop("behavior", None)
        claim["status"] = "undetermined"
        claim["reason"] = "Observation not supplied"
    ignored = packet["root"] / "local-config.txt"
    old = ignored.read_bytes()
    try:
        ignored.write_text("changed fixture context\n")
        report = _audit(packet)
    finally:
        ignored.write_bytes(old)
    assert report["evidence"]["binding_status"] == "stale"
    assert report["criteria"][-1]["verification"]["status"] == "stale"
    assert not report["candidate_preview"]


@pytest.mark.parametrize("relevance", ["partial", "unrelated"])
def test_existing_incomplete_behavior_mapping_does_not_masquerade_as_absent_evidence(packet, relevance):
    packet["review"]["criteria"][-1]["behavior"] = copy.deepcopy(packet["review"]["criteria"][0]["behavior"])
    packet["review"]["criteria"][-1]["behavior"]["relevance"] = relevance
    report = _audit(packet)
    assert all(c["audit_evidence"]["criterion_id"] != "AC-07" for c in report["candidate_preview"])
    assert report["criteria"][-1]["completion_claim"]["status"] == "unverified"


def test_partial_failure_cannot_contradict_whole_completion_claim(packet):
    packet["review"]["criteria"][1]["behavior"]["relevance"] = "partial"
    report = _audit(packet)
    assert report["criteria"][1]["verification"]["status"] == "failed"
    assert report["criteria"][1]["completion_claim"]["status"] == "unverified"
    assert not report["completion_claims"]["contradicted"]


def test_undetermined_judgment_does_not_become_false_completion_accusation(packet):
    packet["review"]["criteria"][1]["status"] = "undetermined"
    report = _audit(packet)
    assert report["criteria"][1]["verification"]["status"] == "failed"
    assert report["criteria"][1]["completion_claim"]["status"] == "unverified"


def test_unknown_follow_up_is_not_interpreted_as_execution_authority(packet):
    packet["review"]["criteria"][-1]["follow_up"] = "execute-and-accept"
    with pytest.raises(result_audit.AuditInputError, match="follow_up"):
        _audit(packet)


@pytest.mark.parametrize("completed", ["true", 1, None])
def test_named_completion_declaration_requires_real_boolean(packet, completed):
    requirements = json.loads(packet["requirements"].read_text())
    requirements["sections"]["acceptance_criteria"][0]["completed"] = completed
    _write(packet["requirements"], requirements)
    with pytest.raises(result_audit.AuditInputError, match="boolean"):
        _audit(packet)


def test_markdown_checkbox_is_preserved_by_position_without_changing_legacy_parser():
    text = "- [x] Same wording\n- [ ] Same wording\n- Unmarked requirement\n"
    legacy = acceptance_verify.parse_criteria(text)
    assert legacy == [{"id": "AC-1", "text": "Same wording"}, {"id": "AC-2", "text": "Same wording"},
                      {"id": "AC-3", "text": "Unmarked requirement"}]
    captured = acceptance_verify.parse_criteria(text, include_completion_claims=True)
    assert [c.get("completion_claimed") for c in captured] == [True, False, None]
    assert [{k: v for k, v in c.items() if k != "completion_claimed"} for c in captured] == legacy


def test_checkbox_example_in_code_fence_is_not_a_completion_declaration():
    fence = chr(96) * 3
    rows = acceptance_verify.parse_criteria(f"{fence}md\n- [x] Example only\n{fence}\n- [x] Real requirement\n",
                                           include_completion_claims=True)
    assert next(r for r in rows if r["text"] == "Example only").get("completion_claimed") is None
    assert next(r for r in rows if r["text"] == "Real requirement")["completion_claimed"] is True


def test_external_markdown_report_keeps_checked_failed_criterion_and_unchecked_unknown(packet):
    path = packet["directory"] / "criteria.md"
    path.write_text("- [x] Only selected region remains\n- [x] Preserve input order\n- [ ] Empty input produces an empty result\n")
    packet["requirements"] = path
    packet["review"]["external_audit"]["requirements_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    for n, claim in enumerate(packet["review"]["criteria"], 1):
        claim["id"] = f"AC-{n}"
    run, report = _cli(packet)
    assert run.returncode == 1, run.stdout + run.stderr
    assert report["completion_claims"]["contradicted"] == ["AC-2"]
    assert report["criteria"][2]["completion_claim"] == {"declared": False, "status": "not_claimed"}
    assert len(report["candidate_preview"]) == 2


def test_read_only_follow_up_preserves_project_packet_and_observation_count(packet):
    _seal(packet)
    before = (_inventory(packet["root"]), _inventory(packet["directory"]))
    run, report = _cli(packet)
    assert run.returncode == 1 and len(report["candidate_preview"]) == 2
    assert before == (_inventory(packet["root"]), _inventory(packet["directory"]))
    assert (packet["root"].parent / "calls").read_text() == "2"


def test_human_report_names_contradicted_completion_and_requested_verification(packet, capsys):
    code = result_audit.main(_arguments(packet)[:-1])
    output = capsys.readouterr().out
    assert code == 1
    assert "Отметка о завершении: противоречит наблюдению" in output
    assert "Проверить критерий AC-07" in output
    assert "Отметка о завершении: unverified" not in output


def test_both_work_kinds_use_same_intake_without_fabricating_missing_run_then_replay_is_dry(tmp_path):
    source, documents = tmp_path / "source", tmp_path / "packet"
    source.mkdir()
    documents.mkdir()
    packet = _three(_produce(source, reverse=True, plan_text=PLAN), documents)
    _gap_scope(packet)
    _, report = _cli(packet)
    selected = [x["id"] for x in report["candidate_preview"]]
    extra = [arg for cid in selected for arg in ("--accept-candidate", cid)]
    before = _inventory(packet["root"])
    run, report = _cli(packet, *extra, "--apply")
    assert run.returncode == 1 and report["candidate_intake"]["applied"], run.stdout + run.stderr
    after = _inventory(packet["root"])
    assert {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)} == {"planning/plan.yaml"}
    plan = delivery_plan.load(packet["root"])
    assert not delivery_plan.validate(plan)["errors"]
    fix, verify = plan["work"][-2:]
    assert fix["type"] == "engineering" and verify["type"] == "quality" and verify["owner_role"] == "qa"
    trace = verify["audit_evidence"]
    assert trace["follow_up_kind"] == "verification"
    assert trace["verification"] == {"status": "not_checked", "relevance": None, "exit_code": None}
    for key in ("command_sha256", "scenario_quote_sha256", "source", "scenario", "context", "observed_at", "log_sha256"):
        assert trace[key] is None, key
    view = subprocess.run([sys.executable, "-B", "-m", "ai_ops_kit.cli.ai_ops_cli", "work", "show",
        verify["id"], str(packet["root"]), "--json"], cwd=KIT, capture_output=True, text=True, timeout=20)
    assert view.returncode == 0, view.stdout + view.stderr
    recorded = json.loads(view.stdout)["audit_trace"]
    assert recorded["verified"] is False and recorded["recorded"]["verification"]["status"] == "not_checked"
    assert recorded["recorded"]["follow_up_kind"] == "verification"
    assert recorded["recorded"]["completion_claim"]["status"] == "unverified"
    assert recorded["recorded"]["semantic_gap"]["status"] == "reported"
    assert recorded["recorded"]["semantic_gap"]["automatically_verified"] is False
    again, replay = _cli(packet, *extra, "--apply")
    assert again.returncode == 1 and not replay["candidate_intake"]["applied"]
    assert set(replay["candidate_intake"]["skipped_existing"]) == {fix["id"], verify["id"]}
    assert after == _inventory(packet["root"])
    assert (source / "calls").read_text() == "2"


@pytest.mark.parametrize("opening,inside", [(4, chr(96) * 3), (3, chr(96) * 3 + "python")])
def test_only_valid_closing_fence_can_end_example(opening, inside):
    tick = chr(96)
    text = tick * opening + "md\n" + inside + "\n- [x] Example only\n" + tick * opening + "\n- [x] Real\n"
    legacy = acceptance_verify.parse_criteria(text)
    captured = acceptance_verify.parse_criteria(text, include_completion_claims=True)
    assert next(r for r in captured if r["text"] == "Example only").get("completion_claimed") is None
    assert next(r for r in captured if r["text"] == "Real")["completion_claimed"] is True
    assert [{k: v for k, v in r.items() if k != "completion_claimed"} for r in captured] == legacy


def _gap_scope(packet):
    files = result_audit._snapshot(packet["root"])[0]["files"]
    packet["review"]["external_audit"]["reviewed_sources"] = {name: info["sha256"] for name, info in files.items()}
    packet["review"]["criteria"][1]["gap"] = "implementation"
    packet["review"]["criteria"][2]["gap"] = "test"


def test_semantic_gaps_keep_machine_facts_and_independent_scoped_assessment_separate(packet):
    _gap_scope(packet)
    report = _audit(packet)
    failed, untested = report["criteria"][1:]
    assert failed["semantic_gap"]["kind"] == "implementation" and untested["semantic_gap"]["kind"] == "test"
    assert all(r["semantic_gap"]["status"] == "reported" and not r["semantic_gap"]["automatically_verified"]
               for r in (failed, untested))
    assert failed["implementation"]["status"] == "located_quote" and failed["verification"]["status"] == "failed"
    assert untested["verification"]["status"] == "not_checked" and not report["ready"]
    assert [c["title"] for c in report["candidate_preview"]] == [
        "Реализовать критерий REQ-ORDER", "Обеспечить проверку критерия AC-07"]
    assert all("всём проекте" in c["rationale"] for c in report["candidate_preview"])


@pytest.mark.parametrize("incomplete", ["omitted", "missing-key", "extra-key", "wrong-hash"])
def test_incomplete_source_inventory_cannot_promote_gap_or_create_new_proposals(packet, incomplete):
    _gap_scope(packet)
    scope = packet["review"]["external_audit"]
    if incomplete == "omitted":
        scope.pop("reviewed_sources")
    elif incomplete == "missing-key":
        scope["reviewed_sources"].pop("filter.py")
    elif incomplete == "extra-key":
        scope["reviewed_sources"]["unreviewed.py"] = "0" * 64
    else:
        scope["reviewed_sources"]["filter.py"] = "0" * 64
    report = _audit(packet)
    assert not report["candidate_preview"]
    assert [r["semantic_gap"]["status"] for r in report["criteria"][1:]] == ["unverified", "unverified"]


def test_untrusted_scoped_assertions_cannot_promote_semantic_gaps(packet):
    _gap_scope(packet)
    evidence, _, _ = _seal(packet)
    report = result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence)
    assert all("semantic_gap" not in r for r in report["criteria"])
    assert not report["candidate_preview"]


def test_actual_confirmed_scenario_cannot_be_relabelled_as_missing_test(packet):
    _gap_scope(packet)
    claim = packet["review"]["criteria"][0]
    claim.update(gap="test", follow_up="verification")
    report = _audit(packet)
    row = report["criteria"][0]
    assert row["verification"]["status"] == "confirmed" and row["acceptance"]["status"] == "accepted"
    assert row["semantic_gap"]["status"] == "unverified"
    assert all(c["audit_evidence"]["criterion_id"] != "REQ-FILTER" for c in report["candidate_preview"])
