"""Трассировка остатка приёмки #1446 к регрессиям (#1439 failure modes 3 и 5).

Не дублирует сами проверки: фиксирует, какие nodeid должны существовать, пока работа
`kit-plans-own-releases` не закрыта владельцем.
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]

# failure mode 3: repeat/reorder/interruption → один план, без дублей уведомлений
MODE_3 = [
    "tests/unit/test_release_plan_state.py::test_same_facts_repeated_or_reordered_do_not_create_notice",
    "tests/unit/test_release_plan_state.py::test_semantic_failure_gets_one_deterministic_transition_not_human_receipt",
    "tests/unit/test_release_plan_state.py::test_refresh_recovers_skipped_summary_once_for_next_run",
    "tests/unit/test_release_plan.py::test_milestone_pr_order_follows_goals_without_reordering_included_commits",
    "tests/unit/test_release_plan_etag_capture.py::test_capture_revalidates_real_client_workflow_pages[unchanged]",
]

# failure mode 5 + per-child observation CLI (delivery/recovery отдельно от публичного плана)
MODE_5_AND_CHILD = [
    "tests/unit/test_release_plan_state.py::test_uncertain_or_foreign_step_never_reissues_notice",
    "tests/unit/test_release_child_observation.py::test_owner_cli_reads_selected_repositories_and_preserves_git_state",
    "tests/unit/test_release_child_observation.py::test_rebased_pr_with_no_net_version_change_cannot_claim_its_last_commit",
    "tests/unit/test_release_child_observation.py::test_unverified_version_never_claims_delivery",
]

ACCEPTANCE = [(m, n) for m, nodes in (("mode3", MODE_3), ("mode5_child", MODE_5_AND_CHILD)) for n in nodes]


@pytest.mark.parametrize("mode,nodeid", ACCEPTANCE)
def test_acceptance_regression_exists(mode, nodeid):
  del mode
  proc = subprocess.run(
      [sys.executable, "-m", "pytest", "--collect-only", "-q", nodeid],
      capture_output=True,
      text=True,
      cwd=str(ROOT),
  )
  assert proc.returncode == 0, proc.stdout + proc.stderr
  assert nodeid.split("::")[-1] in proc.stdout or nodeid in proc.stdout