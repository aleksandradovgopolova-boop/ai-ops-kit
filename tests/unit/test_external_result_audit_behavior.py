"""Реальный collector, fixture независимого review и внешний анализ без исполнения."""
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

from ai_ops_kit.cli import result_audit
from ai_ops_kit.engine import tool_broker
from ai_ops_kit.gates import evidence_collector
from ai_ops_kit.planning import candidate_intake, delivery_plan
from ai_ops_kit.shared import claim_provenance
from test_external_result_audit import KIT, _git, _inventory, project as base_project


SCRIPT = '''import importlib.util, json, sys, traceback
from pathlib import Path
scenario, output, counter = sys.argv[1:]
calls = Path(counter)
calls.write_text(str(int(calls.read_text()) + 1) if calls.exists() else '1')
with Path(output).open('w', encoding='utf-8') as log:
    try:
        spec = importlib.util.spec_from_file_location('subject', Path.cwd() / 'filter.py')
        subject = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(subject)
        items = [{'id': 1, 'region': 'north'}, {'id': 2, 'region': 'south'}, {'id': 3, 'region': 'north'}]
        north = subject.by_region(items, 'north')
        print('observed=' + json.dumps(north, sort_keys=True), file=log)
        if scenario == 'filter':
            assert north and all(item['region'] == 'north' for item in north)
        elif scenario == 'order':
            assert [item['id'] for item in north] == [1, 3]
        else:
            raise ValueError('unknown scenario')
        print(scenario + ' PASS', file=log)
    except Exception:
        print(scenario + ' FAIL', file=log)
        traceback.print_exc(file=log)
        raise SystemExit(1)
'''


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _produce(directory, *, reverse=False, plan_text=None):
    root, requirements, _, base, _ = base_project.__wrapped__(directory)
    if plan_text is not None:
        (root / "planning").mkdir()
        (root / "planning/plan.yaml").write_text(plan_text, encoding="utf-8")
    (root / "check_behavior.py").write_text(SCRIPT, encoding="utf-8")
    (root / ".gitignore").write_text("local-config.txt\n", encoding="utf-8")
    (root / "local-config.txt").write_text("strict\n", encoding="utf-8")
    result = "list(reversed(filtered))" if reverse else "filtered"
    (root / "filter.py").write_text("from pathlib import Path\ndef by_region(items, region):\n"
        "    if Path('local-config.txt').read_text().strip() == 'bypass':\n        return items\n"
        "    filtered = [item for item in items if item['region'] == region]\n"
        "    return " + result + "\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "behavior fixture")
    head = _git(root, "rev-parse", "HEAD")
    _write(requirements, {"sections": {"acceptance_criteria": [
        {"id": "REQ-FILTER", "text": "Only selected region remains"},
        {"id": "REQ-ORDER", "text": "Preserve input order"}]}})
    commands = [shlex.join([sys.executable, "-I", "-S", "-B", "check_behavior.py", scenario,
                            str(directory / (scenario + ".log")), str(directory / "calls")])
                for scenario in ("filter", "order")]
    profile = {"stacks": [{"language": "python", "commands": {"test": cmd}} for cmd in commands]}
    contexts = {}
    def context():
        value = claim_provenance.python_context(root, isolated_stdlib=True)
        value["environment"] = claim_provenance.digest(tool_broker.scrub_env())
        contexts[claim_provenance.digest(value)] = value
        return value
    before = result_audit._snapshot(root)[1]
    collection = evidence_collector.collect(profile, root, tool_broker.Policy(level="execution"),
                                            broker=tool_broker, verification_context=context)
    assert result_audit._snapshot(root)[1] == before
    assert (directory / "calls").read_text() == "2"  # настоящий запуск каждого сценария
    collection_path = directory / "collection.json"
    collection_hash = _write(collection_path, collection)
    criteria = []
    for index, (scenario, cid) in enumerate((("filter", "REQ-FILTER"), ("order", "REQ-ORDER"))):
        run = collection["checks"]["test"]["runs"][index]
        assert run["receipt"]["input_stability"] == "stable"
        passed = run["exit_code"] == 0
        criteria.append({"id": cid, "status": "met" if passed else "unmet", "source": "filter.py",
            "quote": "item['region'] == region", "reason": "fixture independently inspected this assertion",
            "behavior": {"scenario": scenario, "relevance": "covers", "reason": "assertion checks this requirement",
                "source": "check_behavior.py", "quote": ("assert north and all" if not index else
                    "assert [item['id'] for item in north] == [1, 3]"),
                "check": "test", "run": index, "command": commands[index],
                "collector_tree": run["receipt"]["inputs"]["tree"],
                "context": contexts[run["receipt"]["inputs"]["context"]],
                "log": {"path": scenario + ".log", "sha256": hashlib.sha256((directory / (scenario + ".log")).read_bytes()).hexdigest(),
                        "quote": scenario + (" PASS" if passed else " FAIL"), "complete": True}}})
    review = {"schema_version": 1, "kind": "acceptance-result", "tested_revision": head,
        "reviewer": "independent-review-fixture", "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "external_audit": {"root": str(root.resolve()), "base": base, "head": head,
            "requirements_sha256": hashlib.sha256(requirements.read_bytes()).hexdigest(),
            "input_fingerprint": before, "writer_session": "writer-fixture", "verification_sha256": collection_hash},
        "criteria": criteria}
    return {"root": root, "requirements": requirements, "base": base, "head": head,
            "review": review, "collection": collection, "directory": directory}


@pytest.fixture(scope="module")
def observed(tmp_path_factory):
    return _produce(tmp_path_factory.mktemp("actual-behavior"))


@pytest.fixture(scope="module")
def mixed_observed(tmp_path_factory):
    return _produce(tmp_path_factory.mktemp("mixed-behavior"), reverse=True)


@pytest.fixture
def packet(observed, tmp_path):
    return _packet(observed, tmp_path)


def _packet(observed, directory):
    packet = {**observed, "review": copy.deepcopy(observed["review"]),
              "collection": copy.deepcopy(observed["collection"]), "directory": directory}
    packet["requirements"] = directory / "requirements.yaml"
    packet["requirements"].write_bytes(observed["requirements"].read_bytes())
    for name in ("filter.log", "order.log"):
        (directory / name).write_bytes((observed["directory"] / name).read_bytes())
    return packet


def _seal(packet):
    verification = packet["directory"] / "collection.json"
    packet["review"]["external_audit"]["verification_sha256"] = _write(verification, packet["collection"])
    evidence = packet["directory"] / "review.json"
    digest = _write(evidence, packet["review"])
    return evidence, verification, digest


def _audit(packet):
    evidence, verification, digest = _seal(packet)
    return result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence,
                             verification=verification, operator_review_sha256=digest, writer_session="writer-fixture")


def test_real_observations_are_confirmed_without_reexecuting_project(packet, monkeypatch):
    evidence, verification, digest = _seal(packet)
    before = (_inventory(packet["root"].parent), _inventory(packet["directory"]))
    original = result_audit.subprocess.run
    def only_git(argv, *args, **kwargs):
        assert argv[0] == "git", "analysis must not execute project code"
        return original(argv, *args, **kwargs)
    monkeypatch.setattr(result_audit.subprocess, "run", only_git)
    report = result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence,
        verification=verification, operator_review_sha256=digest, writer_session="writer-fixture")
    assert report["criteria_verified"] and report["criteria_accepted"], report["criteria"]
    assert report["counts"]["verification"] == {"confirmed": 2}
    assert report["counts"]["acceptance"] == {"accepted": 2}
    assert all(row["verification"]["context_scope"] == "recorded_environment_only" for row in report["criteria"])
    assert not report["ready"] and not report["executed_project_commands"]
    assert before == (_inventory(packet["root"].parent), _inventory(packet["directory"]))


def test_external_installer_reads_attested_packet_without_project_writes(packet):
    evidence, verification, digest = _seal(packet)
    before = (_inventory(packet["root"].parent), _inventory(packet["directory"]))
    run = subprocess.run([sys.executable, "-B", str(KIT / "installer/ai_ops.py"), "audit", "result",
        "--requirements", str(packet["requirements"]), "--base", packet["base"], "--head", packet["head"],
        "--evidence", str(evidence), "--verification", str(verification), "--operator-review-sha256", digest,
        "--writer-session", "writer-fixture", "--json"], cwd=packet["root"], capture_output=True, text=True, timeout=10)
    assert run.returncode == 1, run.stdout + run.stderr
    report = json.loads(run.stdout)
    assert report["criteria_verified"] and report["evidence"]["provenance"] == "operator-attested"
    assert before == (_inventory(packet["root"].parent), _inventory(packet["directory"]))


def test_same_unattested_documents_remain_untrusted(packet):
    evidence, _, _ = _seal(packet)
    report = result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence)
    assert report["evidence"]["provenance"] == "supplied-untrusted"
    assert not report["criteria_verified"] and not report["criteria_accepted"]


@pytest.mark.parametrize("who", ["writer-fixture", " WRITER-FIXTURE ", "ｗｒｉｔｅｒ-ｆｉｘｔｕｒｅ", "author", "self"])
def test_writer_cannot_authenticate_own_acceptance(packet, who):
    packet["review"]["reviewer"] = who
    with pytest.raises(result_audit.AuditInputError, match="writer"):
        _audit(packet)


@pytest.mark.parametrize("field", ["root", "base", "head", "requirements_sha256", "input_fingerprint"])
def test_stale_binding_is_reported_per_criterion(packet, field):
    packet["review"]["external_audit"][field] = "old-scope"
    report = _audit(packet)
    assert all(row["verification"]["status"] == "stale" and row["acceptance"]["status"] == "stale"
               for row in report["criteria"])
    assert not report["criteria_verified"] and not report["criteria_accepted"]


def test_irrelevant_green_test_does_not_confirm_criterion(packet):
    packet["review"]["criteria"][0]["behavior"].update(relevance="unrelated", reason="passing check does not test filtering")
    report = _audit(packet)
    assert report["criteria"][0]["verification"]["status"] == "not_checked"
    assert report["criteria"][0]["acceptance"]["status"] != "accepted"
    assert report["criteria"][1]["verification"]["status"] == "confirmed"


def test_partial_scenario_and_undetermined_decision_remain_separate(packet):
    packet["review"]["criteria"][0]["behavior"]["relevance"] = "partial"
    packet["review"]["criteria"][1].update(status="undetermined", reason="requires owner decision")
    report = _audit(packet)
    assert report["criteria"][0]["verification"]["status"] == "partial"
    assert report["criteria"][1]["verification"]["status"] == "confirmed"
    assert report["criteria"][1]["acceptance"]["status"] == "needs_decision"
    assert not report["criteria_accepted"]


def test_failed_run_does_not_turn_other_successful_scenario_into_failure(mixed_observed, tmp_path):
    report = _audit(_packet(mixed_observed, tmp_path))
    assert report["criteria"][0]["verification"]["status"] == "confirmed"
    assert report["criteria"][0]["acceptance"]["status"] == "accepted"
    assert report["criteria"][1]["verification"]["status"] == "failed"
    assert report["criteria"][1]["acceptance"]["status"] == "not_accepted"
    assert not report["criteria_verified"]
    [candidate] = report["candidate_preview"]
    assert candidate["audit_evidence"]["criterion_id"] == "REQ-ORDER"


def test_external_preview_is_scoped_repeatable_and_dry(mixed_observed, tmp_path):
    packet = _packet(mixed_observed, tmp_path)
    requirements = json.loads(packet["requirements"].read_text())
    requirements["sections"]["acceptance_criteria"].append({"id": "REQ-EXPORT", "text": "Export as CSV"})
    packet["review"]["external_audit"]["requirements_sha256"] = _write(packet["requirements"], requirements)
    packet["review"]["criteria"].append({"id": "REQ-EXPORT", "status": "undetermined", "reason": "not observed"})
    evidence, verification, digest = _seal(packet)
    before = (_inventory(packet["root"].parent), _inventory(tmp_path))
    cmd = [sys.executable, "-B", str(KIT / "installer/ai_ops.py"), "audit", "result",
           "--requirements", str(packet["requirements"]), "--base", packet["base"], "--head", packet["head"],
           "--evidence", str(evidence), "--verification", str(verification), "--operator-review-sha256", digest,
           "--writer-session", "writer-fixture", "--json"]
    run = subprocess.run(cmd, cwd=packet["root"], capture_output=True, text=True, timeout=10)
    assert run.returncode == 1, run.stdout + run.stderr
    report = json.loads(run.stdout)
    [candidate] = report["candidate_preview"]
    assert [r["verification"]["status"] for r in report["criteria"]] == ["confirmed", "failed", "not_checked"]
    assert report["evidence"]["binding_status"] == "matched"
    assert not report["ready"] and not report["executed_project_commands"]
    assert candidate["kind"] == "CandidateWork" and candidate["status"] == "draft"
    assert candidate["active"] is False and candidate["requires_human_decision"] is True
    assert candidate["audit_evidence"]["criterion_id"] == "REQ-ORDER"
    assert candidate["audit_evidence"]["head"] == packet["head"]
    assert candidate["audit_evidence"]["review_sha256"] == digest
    assert candidate["audit_evidence"]["log_sha256"] == packet["review"]["criteria"][1]["behavior"]["log"]["sha256"]
    assert "Отсутствие реализации не установлено" in candidate["rationale"]
    assert before == (_inventory(packet["root"].parent), _inventory(tmp_path))
    # Повтор того же привязанного требования не создаёт иной ID при новом удостоверении.
    packet["review"]["reviewer"] = "independent-review-second-fixture"
    [again] = _audit(packet)["candidate_preview"]
    assert again["id"] == candidate["id"] and again["audit_evidence"]["review_sha256"] != digest
    # Приёмка остаётся отдельной; проверяем форму существующим dry-run, не меняя проверяемый проект.
    owner = tmp_path / "owner-plan"
    plan = owner / "planning/plan.yaml"
    plan.parent.mkdir(parents=True)
    text = ("schema_version: 1\nkind: delivery-plan\ngoals:\n  - id: product\n    title: Product\n"
            "    outcome:\n      done: false\nwork:\n  - id: other\n    title: Other\n"
            "    type: engineering\n    goal: product\n    status: todo\n    owner_role: engineer\n")
    plan.write_text(text)
    dry = candidate_intake.accept_candidates(owner, [candidate["id"]], [candidate], apply=False)
    [draft] = dry["to_add"]
    assert not dry["applied"] and delivery_plan._engine_id_ok(draft["id"])
    assert plan.read_text() == text
    existing = text.replace("id: other", "id: " + draft["id"])
    plan.write_text(existing)
    dedup = candidate_intake.accept_candidates(owner, [again["id"]], [again], apply=False)
    assert dedup["skipped_existing"] == [draft["id"]] and not dedup["to_add"] and not dedup["applied"]
    assert plan.read_text() == existing


@pytest.mark.parametrize("change", ["partial", "unrelated", "undetermined", "missing-behavior", "incomplete-log",
                                    "stale-binding", "untrusted", "writer"])
def test_candidate_preview_refuses_uncertain_or_untrusted_failure(mixed_observed, tmp_path, change):
    packet = _packet(mixed_observed, tmp_path)
    claim = packet["review"]["criteria"][1]
    if change in ("partial", "unrelated"):
        claim["behavior"]["relevance"] = change
    elif change == "undetermined":
        claim["status"] = "undetermined"
    elif change == "missing-behavior":
        del claim["behavior"]
    elif change == "incomplete-log":
        claim["behavior"]["log"]["complete"] = False
    elif change == "stale-binding":
        packet["review"]["external_audit"]["input_fingerprint"] = "old-scope"
    elif change == "writer":
        packet["review"]["reviewer"] = "writer-fixture"
        with pytest.raises(result_audit.AuditInputError, match="writer"):
            _audit(packet)
        return
    if change == "untrusted":
        evidence, _, _ = _seal(packet)
        report = result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence)
    else:
        report = _audit(packet)
    assert not report["candidate_preview"]
    if change == "partial":  # отказ именно по релевантности, несмотря на настоящий FAIL
        assert report["criteria"][1]["verification"]["status"] == "failed"


@pytest.mark.parametrize("change", ["reused", "no-context", "incomplete-log", "missing-behavior", "no-receipt"])
def test_incomplete_or_reused_pass_is_not_a_new_observation(packet, change):
    behavior = packet["review"]["criteria"][0]["behavior"]
    run = packet["collection"]["checks"]["test"]["runs"][0]
    if change == "reused":
        run["receipt"]["reused"] = True
    elif change == "no-context":
        behavior["context"]["complete"] = False
    elif change == "incomplete-log":
        behavior["log"]["complete"] = False
    elif change == "missing-behavior":
        del packet["review"]["criteria"][0]["behavior"]
    else:
        del run["receipt"]
    row = _audit(packet)["criteria"][0]
    assert row["verification"]["status"] == "not_checked" and row["acceptance"]["status"] != "accepted"


@pytest.mark.parametrize("change", ["command", "context", "tree", "log-hash", "log-path", "source", "run", "before-run"])
def test_contradictory_attested_inputs_refuse(packet, change):
    behavior = packet["review"]["criteria"][0]["behavior"]
    if change == "command":
        behavior["command"] = "python unrelated.py"
    elif change == "context":
        behavior["context"]["dependencies"] = "0" * 64
    elif change == "tree":
        behavior["collector_tree"] = "0" * 64
    elif change == "log-hash":
        behavior["log"]["sha256"] = "0" * 64
    elif change == "log-path":
        behavior["log"]["path"] = "../outside.log"
    elif change == "source":
        behavior["source"] = "../outside.py"
    elif change == "run":
        behavior["run"] = True
    else:
        packet["review"]["reviewed_at"] = "2000-01-01T00:00:00+00:00"
    with pytest.raises((result_audit.AuditInputError, ValueError)):
        _audit(packet)


def test_hash_from_writer_without_operator_attestation_does_not_enable_verification(packet):
    evidence, verification, _ = _seal(packet)
    with pytest.raises(result_audit.AuditInputError, match="удостоверенный режим"):
        result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence,
                           verification=verification, writer_session="writer-fixture")


def test_wrong_operator_digest_refuses(packet):
    evidence, verification, _ = _seal(packet)
    with pytest.raises(result_audit.AuditInputError, match="операторским SHA256"):
        result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence,
            verification=verification, operator_review_sha256="0" * 64, writer_session="writer-fixture")


def test_missing_independent_identity_refuses(packet):
    del packet["review"]["reviewer"]
    with pytest.raises(result_audit.AuditInputError, match="reviewer"):
        _audit(packet)


def test_old_artifact_hash_does_not_become_current_after_operator_attestation(packet):
    packet["review"]["artifact_hashes"] = {"filter.py": "0" * 64}
    report = _audit(packet)
    assert report["evidence"]["binding_status"] == "stale"
    assert all(row["verification"]["status"] == "stale" for row in report["criteria"])


def test_wrong_implementation_quote_does_not_become_accepted(packet):
    packet["review"]["criteria"][0]["quote"] = "this code does not exist in the implementation"
    row = _audit(packet)["criteria"][0]
    assert row["verification"]["status"] == "confirmed"
    assert row["implementation"]["status"] == "unknown"
    assert row["acceptance"]["status"] == "needs_decision"


@pytest.mark.parametrize("status", ["SKIP", "BLOCKED", "NOT_RUN"])
def test_nonexecuted_status_never_confirms_a_criterion(packet, status):
    packet["collection"]["checks"]["test"]["runs"][0]["receipt"]["status"] = status
    row = _audit(packet)["criteria"][0]
    assert row["verification"]["status"] == "not_checked" and row["acceptance"]["status"] != "accepted"


@pytest.mark.parametrize("change", ["changed-log", "missing-log", "symlink-log", "unquoted-log"])
def test_log_must_be_complete_present_regular_and_grounded(packet, change):
    path = packet["directory"] / "filter.log"
    if change == "changed-log":
        path.write_text("altered", encoding="utf-8")
    elif change == "missing-log":
        path.unlink()
    elif change == "symlink-log":
        path.unlink()
        try:
            path.symlink_to(packet["directory"] / "order.log")
        except OSError:
            pytest.skip("symlinks unavailable")
    else:
        packet["review"]["criteria"][0]["behavior"]["log"]["quote"] = "not observed in the actual log"
    with pytest.raises((result_audit.AuditInputError, OSError, ValueError)):
        _audit(packet)


def test_attachment_changed_during_analysis_refuses(packet, monkeypatch):
    original = result_audit._snapshot
    count = 0
    def mutate_after_proof(root):
        nonlocal count
        count += 1
        if count == 2:
            (packet["directory"] / "filter.log").write_text("changed after it was checked", encoding="utf-8")
        return original(root)
    monkeypatch.setattr(result_audit, "_snapshot", mutate_after_proof)
    with pytest.raises(result_audit.AuditInputError, match="артефакт изменился"):
        _audit(packet)


def test_zero_criteria_never_means_everything_verified(packet):
    requirements = packet["directory"] / "empty.md"
    requirements.write_text("", encoding="utf-8")
    report = result_audit.audit(packet["root"], requirements, packet["base"], packet["head"])
    assert report["counts"]["total"] == 0 and "полнота не оценена" in report["summary"]
    assert not report["criteria_verified"] and not report["criteria_accepted"]


def test_human_report_names_confirmed_behavior_acceptance_and_next_action(packet, capsys, monkeypatch):
    evidence, verification, digest = _seal(packet)
    monkeypatch.chdir(packet["root"])
    code = result_audit.main([str(packet["root"]), "--requirements", str(packet["requirements"]),
        "--base", packet["base"], "--head", packet["head"], "--evidence", str(evidence),
        "--verification", str(verification), "--operator-review-sha256", digest, "--writer-session", "writer-fixture"])
    text = capsys.readouterr().out
    assert code == 1 and "поведение подтверждено по 2" in text
    assert "поведение проверено в указанной среде" in text and "принято независимым принимающим" in text
    assert "Далее:" in text


def test_duplicate_json_identity_cannot_hide_writer_in_attested_review(packet):
    evidence, verification, _ = _seal(packet)
    raw = evidence.read_text(encoding="utf-8").replace('"reviewer":', '"reviewer": "writer-fixture", "reviewer":', 1)
    evidence.write_text(raw, encoding="utf-8")
    with pytest.raises(result_audit.AuditInputError, match="повторное JSON-поле"):
        result_audit.audit(packet["root"], packet["requirements"], packet["base"], packet["head"], evidence,
            verification=verification, operator_review_sha256=result_audit._digest(evidence.read_bytes()), writer_session="writer-fixture")


@pytest.mark.parametrize("value", [None, [], "invalid", {"before": []}])
def test_malformed_receipt_observation_cannot_become_confirmed(packet, value):
    packet["collection"]["checks"]["test"]["runs"][0]["receipt"]["input_observation"] = value
    row = _audit(packet)["criteria"][0]
    assert row["verification"]["status"] == "not_checked"


def test_aggregate_not_run_cannot_promote_historical_run(packet):
    packet["collection"]["checks"]["test"]["status"] = "not_run"
    assert all(row["verification"]["status"] == "not_checked" for row in _audit(packet)["criteria"])


def test_changed_ignored_input_invalidates_actual_behavior_even_when_audit_hash_matches(packet):
    root = packet["root"]
    path = root / "local-config.txt"
    previous = path.read_bytes()
    before = result_audit._snapshot(root)[1]
    path.write_text("bypass\n", encoding="utf-8")
    try:
        assert result_audit._snapshot(root)[1] == before
        assert _git(root, "check-ignore", "local-config.txt") == "local-config.txt"
        command = shlex.join([sys.executable, "-I", "-S", "-B", "check_behavior.py", "filter",
                              str(packet["directory"] / "bypass.log"), str(packet["directory"] / "bypass-calls")])
        actual = tool_broker.execute({"op": "shell", "command": command}, root, tool_broker.Policy(level="execution"))
        assert actual["exit_code"] == 1 and "filter FAIL" in (packet["directory"] / "bypass.log").read_text()
        report = _audit(packet)
        assert report["evidence"]["binding_status"] == "stale"
        assert all(row["verification"]["status"] == "stale" and row["acceptance"]["status"] == "stale"
                   for row in report["criteria"])
        assert not report["criteria_verified"] and not report["criteria_accepted"]
    finally:
        path.write_bytes(previous)


def test_ignored_input_mutating_during_analysis_refuses(packet, monkeypatch):
    path = packet["root"] / "local-config.txt"
    previous, original, count = path.read_bytes(), result_audit._snapshot, 0
    def mutate_after_consumption(root):
        nonlocal count
        count += 1
        if count == 2:
            path.write_text("bypass\n", encoding="utf-8")
        return original(root)
    monkeypatch.setattr(result_audit, "_snapshot", mutate_after_consumption)
    try:
        with pytest.raises(result_audit.AuditInputError, match="срез входов collector изменился"):
            _audit(packet)
    finally:
        path.write_bytes(previous)


def test_full_collector_read_obeys_existing_file_limit(packet):
    path = packet["root"] / "local-config.txt"
    previous = path.read_bytes()
    path.write_bytes(b"x" * (result_audit.MAX_BYTES + 1))
    try:
        with pytest.raises(result_audit.AuditInputError, match="полный срез"):
            _audit(packet)
    finally:
        path.write_bytes(previous)
