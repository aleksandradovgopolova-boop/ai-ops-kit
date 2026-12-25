"""Внешние тесты валидаторов доменов безопасности, покрытия спецификации и гейтов."""
from __future__ import annotations

from pathlib import Path

import pytest

from validate_security_domains import check as check_security_domains
from validate_spec_coverage import check as check_spec_coverage
from validate_workflow_gates import check as check_workflow_gates


# --- validate_security_domains ---

@pytest.mark.unit
class TestValidateSecurityDomains:
    """Три теста: positive, fail-closed, конкретное сообщение об ошибке."""

    def test_positive_valid_domains(self, tmp_path: Path):
        """Валидный security-domains.yaml → успех (rc=0, нет ошибок)."""
        from validate_security_domains import REQUIRED_DOMAINS

        data = {
            "kind": "security-domains",
            "allowed_evidence_sources": ["secret_scan", "security_reviewer"],
            "domains": [
                {
                    "id": d,
                    "applicability": {"signals": [], "file_patterns": [".*"]},
                    "required_evidence": ["secret_scan"],
                    "deterministic_checks": [],
                    "severity_policy": {"default": "high"},
                    "remediation_template": {"summary": "fix it"},
                }
                for d in REQUIRED_DOMAINS
            ],
        }
        errors = check_security_domains(data)
        assert errors == [], f"Ожидался успех, получены ошибки: {errors}"

    def test_fail_closed_bad_kind(self, tmp_path: Path):
        """Сломанный kind → валидатор ОБЯЗАН вернуть ошибку."""
        errors = check_security_domains({"kind": "not-security"})
        assert len(errors) > 0, "Валидатор пропустил невалидный kind"

    def test_specific_error_message_evidence_outside_allowed(self, tmp_path: Path):
        """required_evidence вне allowed_evidence_sources → конкретное сообщение."""
        data = {
            "kind": "security-domains",
            "allowed_evidence_sources": ["secret_scan"],
            "domains": [
                {
                    "id": "secrets",
                    "applicability": {"file_patterns": [".*"]},
                    "required_evidence": ["magic_evidence"],
                    "severity_policy": {"default": "high"},
                    "remediation_template": {"summary": "fix"},
                }
            ],
        }
        errors = check_security_domains(data)
        matching = [e for e in errors if "magic_evidence" in e and "allowed_evidence_sources" in e]
        assert len(matching) == 1, (
            f"Ожидалось сообщение про 'magic_evidence' и 'allowed_evidence_sources', "
            f"получены: {errors}"
        )


# --- validate_spec_coverage ---

@pytest.mark.unit
class TestValidateSpecCoverage:
    """Три теста: positive, fail-closed, конкретное сообщение об ошибке."""

    def test_positive_valid_coverage(self, tmp_path: Path):
        """Валидный SpecCoverage → успех."""
        data = {
            "kind": "SpecCoverage",
            "level": 1,
            "escalated_from": None,
            "sections": [
                {"id": "goal", "status": "complete", "note": None},
                {"id": "scope", "status": "not_applicable", "note": "не требуется"},
            ],
            "blocking_missing": [],
            "form_errors": [],
            "ready_to_implement": True,
        }
        errors = check_spec_coverage(data)
        assert errors == [], f"Ожидался успех, получены ошибки: {errors}"

    def test_fail_closed_declined_without_note(self, tmp_path: Path):
        """declined без note → валидатор ОБЯЗАН вернуть ошибку."""
        data = {
            "kind": "SpecCoverage",
            "level": 1,
            "escalated_from": None,
            "sections": [
                {"id": "goal", "status": "complete", "note": None},
                {"id": "risky_section", "status": "declined"},
            ],
            "blocking_missing": [],
            "form_errors": [],
            "ready_to_implement": True,
        }
        errors = check_spec_coverage(data)
        assert len(errors) > 0, "Валидатор пропустил declined без note"

    def test_specific_error_message_declined_without_note(self, tmp_path: Path):
        """declined без note → конкретное сообщение с id раздела и словом 'declined'."""
        data = {
            "kind": "SpecCoverage",
            "level": 1,
            "escalated_from": None,
            "sections": [
                {"id": "goal", "status": "complete", "note": None},
                {"id": "budget_section", "status": "declined"},
            ],
            "blocking_missing": [],
            "form_errors": [],
            "ready_to_implement": True,
        }
        errors = check_spec_coverage(data)
        matching = [e for e in errors if "budget_section" in e and "declined" in e]
        assert len(matching) == 1, (
            f"Ожидалось сообщение про 'budget_section' и 'declined', "
            f"получены: {errors}"
        )


# --- validate_workflow_gates ---
# validate_workflow_gates.py не принимает файловый ввод в main() — load() читает из
# хардкоженных путей пакета. Поэтому тестируем check() напрямую с синтетическими данными.

@pytest.mark.unit
class TestValidateWorkflowGates:
    """Три теста: positive, fail-closed, конкретное сообщение об ошибке."""

    def test_positive_consistent_gates(self, tmp_path: Path):
        """Гейт в applicability включает workflow → успех."""
        gates = {
            "lint_check": {
                "applicability": ["all"],
                "blocking": False,
            },
        }
        workflows = {
            "ENGINEERING": {"quality_gates": ["lint_check"]},
        }
        errors, warns = check_workflow_gates(gates, workflows)
        assert errors == [], f"Ожидался успех, получены ошибки: {errors}"

    def test_fail_closed_gate_outside_applicability(self, tmp_path: Path):
        """Гейт вне applicability → валидатор ОБЯЗАН вернуть ошибку."""
        gates = {
            "impl_verify": {
                "applicability": ["ENGINEERING"],
                "blocking": True,
            },
        }
        workflows = {
            "VISUAL": {"quality_gates": ["impl_verify"]},
            "ENGINEERING": {},
        }
        errors, warns = check_workflow_gates(gates, workflows)
        assert len(errors) > 0, "Валидатор пропустил гейт вне applicability"

    def test_specific_error_message_gate_not_in_gates_yaml(self, tmp_path: Path):
        """workflow ссылается на несуществующий гейт → конкретное сообщение с именем гейта."""
        gates = {}
        workflows = {
            "QUICK": {"quality_gates": ["ghost_gate"]},
        }
        errors, warns = check_workflow_gates(gates, workflows)
        matching = [e for e in errors if "ghost_gate" in e and "отсутствует" in e]
        assert len(matching) == 1, (
            f"Ожидалось сообщение про 'ghost_gate' и 'отсутствует', "
            f"получены: {errors}"
        )
