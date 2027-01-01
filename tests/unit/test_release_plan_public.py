"""Публичная release-проекция: приватность, свежесть и переносимость CI receipts."""
from copy import deepcopy
import json

import pytest

from ai_ops_kit.devtools import release_plan as rp, release_plan_sources as src
from test_release_plan_sources import source_case as _source_fixture


@pytest.fixture
def source_case(tmp_path):
    return _source_fixture.__wrapped__(tmp_path)


def test_public_projection_preserves_receipts_without_free_form_channels(source_case):
    from ai_ops_kit.devtools import release_plan_public as public, release_plan_state as state
    root, client = source_case
    report = state.project(rp.build(root, src.capture(root, client)), None,
                           {"run_id": 900, "attempt": 1, "checkout_sha": client.head, "branch": "main"})
    canaries = ("Demo Workspace 7E91", "https://internal.invalid/customer/private-7e91", "work-private-7e91")
    before = deepcopy(report)
    report["cycle_id"] = canaries[2]
    report["selection"] = {"work": [{"work_id": canaries[2], "title": canaries[0], "url": canaries[1]}]}
    report["fragments"] = {"fix": [canaries[0]]}
    report["input_digests"][f"newsfragments/{canaries[2]}.fix.md"] = "e" * 64
    report["metadata"] = {"comment": "<!-- " + canaries[0] + " -->"}
    for row in report.get("implementations", []):
        row["url"] = canaries[1]
        for evidence in row.get("ci_evidence", {}).values():
            evidence["checks"] = [canaries[0]]
    safe = public.project(report, repository=client.repo)
    assert all(value not in json.dumps(safe) for value in canaries), "private fixture escaped public receipt"
    assert safe["semantic_fingerprint"] == before["semantic_fingerprint"]
    assert safe["release_ready"] == before["release_ready"] and safe["plan_ready"] == before["plan_ready"]
    assert safe["publisher"]["digest"] == state.payload_digest(safe)
    assert public.project(safe, repository=client.repo) == safe
    assert report["selection"]["work"][0]["work_id"] == canaries[2]  # owner input untouched


def test_public_projection_keeps_stock_predeploy_validation(source_case):
    from ai_ops_kit.devtools import release_plan_public as public
    root, client = source_case
    safe = public.project(rp.build(root, src.capture(root, client)), repository=client.repo)
    src.verify_projection(root, safe, client)
    safe["input_inventory_digest"] = "0" * 64
    with pytest.raises(ValueError, match="invalid public release projection"):
        src.verify_projection(root, safe, client)


def test_public_projection_inventory_binds_private_filenames_without_exporting_them():
    from ai_ops_kit.devtools import release_plan_public as public
    raw = dict.fromkeys(rp._INPUTS, "b" * 64)
    raw["newsfragments/work-private-7e91.fix.md"] = "c" * 64
    fixed, inventory = public.project_inputs(raw)
    safe = {"input_digests": fixed, "input_inventory_digest": inventory}
    assert "work-private-7e91" not in json.dumps(safe)
    public.verify_inputs(safe, raw)
    raw["newsfragments/work-private-7e91.fix.md"] = "d" * 64
    with pytest.raises(ValueError):
        public.verify_inputs(safe, raw)


def test_public_projection_preserves_skipped_summary_recovery(source_case):
    from ai_ops_kit.devtools import release_plan_public as public, release_plan_state as state
    root, client = source_case
    raw = state.project(rp.build(root, src.capture(root, client)), None)
    prior = public.project(raw, repository=client.repo)
    prior["transition"]["notice_id"] = "d" * 64
    recovered = state.project(raw, prior, skipped_notice="d" * 64)
    assert recovered["transition"].get("recovered_skipped_summary") is True
    assert recovered["transition"]["notice_id"] == "d" * 64
    assert recovered["transition"]["human_delivery"] == "unknown"


def test_public_projection_ci_archive_matches_exact_historical_policy_only():
    names, workflow = ["Historical check"], "docs.yml"
    pr = {"number": 901, "merged": True, "state": "closed", "head_sha": "a" * 40,
          "base_sha": "b" * 40, "merge_parent": "b" * 40}
    run = {"id": 1, "run_attempt": 2, "jobs": []}
    prior = {"public_scope": rp.PUBLIC_PROJECTION_SCOPE, "ci_archive": [{"pr": 901,
        "head": "a" * 40, "base": "b" * 40, "ci_evidence": {workflow: {
            "run": 1, "attempt": 2, "checks_digest": rp.digest(names), "jobs_digest": rp.digest([])}}}]}
    assert rp._archived_binding(pr, run, workflow, names, prior)
    assert not rp._archived_binding(pr, run, workflow, ["Different check"], prior)
    assert not rp._archived_binding(pr, dict(run, run_attempt=3), workflow, names, prior)
    assert not rp._archived_binding(pr, run, workflow, names, {**prior, "public_scope": None})


def test_public_projection_rejects_private_values_in_allowed_evidence_fields(source_case):
    from ai_ops_kit.devtools import release_plan_public as public
    root, client = source_case
    raw = rp.build(root, src.capture(root, client))
    raw["source"]["branch"] = "work-private-7e91"
    with pytest.raises(ValueError) as result:
        public.project(raw, repository=client.repo)
    assert str(result.value) == "invalid public release projection"

