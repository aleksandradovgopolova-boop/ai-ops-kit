"""Закрытая публичная проекция release receipts; исходный отчёт остаётся у владельца."""
from __future__ import annotations

import re

from ai_ops_kit.devtools import release_plan as rp
from ai_ops_kit.ui.presenter_core import message

SCOPE = rp.PUBLIC_PROJECTION_SCOPE
_WORKFLOWS = frozenset({"docs.yml", "pr-smoke.yml", "package-quality.yml", "release.yml"})
_BLOCKERS = frozenset({"unreleased_changes_without_fragments", "major_requires_owner_decision",
    "unverified_merge_provenance", "dependency_evidence_missing", "implementation_ci_incomplete",
    "release_bump_pending", "channel_evidence_missing", "final_release_evidence_required",
    "source_unknown_or_invalid"})
_STATUSES = frozenset({"queued", "in_progress", "completed", "requested", "waiting", "pending"})
_CONCLUSIONS = frozenset({"success", "failure", "neutral", "cancelled", "skipped", "timed_out",
                         "action_required", "stale", "startup_failure"})


def _invalid():
    raise ValueError("invalid public release projection")


def _text(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        _invalid()
    return value


def _sha(value):
    return _text(value, r"[0-9a-f]{40}")


def _digest(value):
    return _text(value, r"[0-9a-f]{64}")


def _number(value):
    if type(value) is not int or not 0 < value < 2**63:
        _invalid()
    return value


def _bool(value):
    if type(value) is not bool:
        _invalid()
    return value


def _enum(*allowed):
    def select(value):
        if value not in allowed or (value is not None and not isinstance(value, str)):
            _invalid()
        return value
    return select


def _optional(select):
    return lambda value: None if value is None else select(value)


def _list(select):
    def project(value):
        if not isinstance(value, list):
            _invalid()
        return [select(item) for item in value]
    return project


def _fields(value, selectors, required=()):
    if not isinstance(value, dict) or any(key not in value for key in required):
        _invalid()
    return {key: select(value[key]) for key, select in selectors.items() if key in value}


def project_inputs(raw):
    """Произвольные имена фрагментов не публикуются; их изменение остаётся проверяемым."""
    if not isinstance(raw, dict) or any(not isinstance(k, str) for k in raw):
        _invalid()
    for value in raw.values():
        _digest(value)
    if any(key not in raw for key in rp._INPUTS):
        _invalid()
    return {key: raw[key] for key in rp._INPUTS}, rp.digest(raw)


def verify_inputs(report, raw):
    fixed, inventory = project_inputs(raw)
    if report.get("input_digests") != fixed or report.get("input_inventory_digest") != inventory:
        _invalid()


def cycle_digest(repository, cycle):
    if not isinstance(cycle, str) or not cycle:
        _invalid()
    return rp.digest({"repository": repository, "cycle": cycle})


def same_public_cycle(report, prior):
    """Сравнение нового исходного цикла с прежним публичным без экспорта intent ID."""
    if prior.get("public_scope") != SCOPE:
        return report.get("cycle_id") == prior.get("cycle_id")
    cycle = report.get("cycle_id")
    if not cycle or report.get("repository") != prior.get("repository"):
        return False
    expected = _digest(cycle) if report.get("public_scope") == SCOPE else cycle_digest(report["repository"], cycle)
    return expected == prior.get("cycle_id")


def _signature(value):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        _invalid()
    return [_number(value[0]), _number(value[1]), _enum(*_STATUSES)(value[2]),
            _enum(None, *_CONCLUSIONS)(value[3])]


def _ci_evidence(value, *, projected):
    if not isinstance(value, dict) or any(key not in _WORKFLOWS for key in value):
        _invalid()
    result = {}
    for workflow, row in value.items():
        if not isinstance(row, dict):
            _invalid()
        if projected:
            if "checks" in row:
                _invalid()
            checks_digest = _digest(row.get("checks_digest"))
        else:
            checks = row.get("checks")
            if ("checks_digest" in row or not isinstance(checks, list) or not checks
                    or any(not isinstance(name, str) or not name for name in checks)
                    or len(set(checks)) != len(checks)):
                _invalid()
            checks_digest = rp.digest(checks)
        safe = _fields(row, {"run": _number, "attempt": _number, "jobs_digest": _digest}, ("run", "attempt"))
        result[workflow] = {**safe, "checks_digest": checks_digest}
    return result


def _validation(value):
    identity = lambda row: _fields(row, {"number": _number, "head_sha": _sha, "base_sha": _sha},
                                   ("number", "head_sha", "base_sha"))
    return _fields(value, {
        "open_ci_queries": _list(lambda row: _fields(row,
            {"identity": identity, "jobs_digest": _digest}, ("identity", "jobs_digest"))),
        "closing_queries": _list(lambda row: _fields(row,
            {"pr": _number, "issues": _list(_number)}, ("pr", "issues"))),
        "issues_digest": _digest,
        "ci_queries": _list(lambda row: _fields(row, {"workflow": _enum(*_WORKFLOWS),
            "sha": _sha, "signature": _list(_signature)}, ("workflow", "sha", "signature"))),
        "release_signature": _list(_signature), "release_jobs_digest": _digest},
        ("open_ci_queries", "closing_queries", "issues_digest", "ci_queries",
         "release_signature", "release_jobs_digest"))


def _safe_message(report):
    if report["cycle_state"] == "idle":
        status, summary = "ok", "После опубликованного выпуска новых изменений пока нет."
    elif report["composition_available"]:
        status = "ok" if report["release_ready"] else "degraded"
        summary = "Состав следующего выпуска рассчитан; готовность показана отдельно."
    else:
        status, summary = "blocked", "Полный состав следующего выпуска не подтверждён."
    return message(status, summary, next_steps=["Сверить готовность по источникам выпуска."],
                   technical={"blockers": report["blockers"], "source": report.get("source")})


def project(report, *, repository):
    """repository задаёт вызывающий доверенный public exporter, а не входной документ."""
    _text(repository, r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
    if not isinstance(report, dict) or report.get("repository") != repository:
        _invalid()
    if report.get("public_scope") not in (None, SCOPE):
        _invalid()
    ci = lambda value: _ci_evidence(value, projected=report.get("public_scope") == SCOPE)
    implementation = lambda row: _fields(row, {"pr": _number, "merge_sha": _sha,
        "head": _sha, "base": _sha, "merged_change_observed": _bool, "ci_observed": _bool,
        "ci_evidence": ci, "closing_issues": _list(_number),
        "independent_review": _enum("unknown")}, ("pr", "head", "base"))
    safe = _fields(report, {
        "schema_version": lambda v: 1 if type(v) is int and v == 1 else _invalid(),
        "kind": _enum("kit-release-plan"),
        "source": _optional(lambda row: _fields(row, {"sha": _sha, "branch": _enum("main"),
            "version": lambda v: _text(v, r"\d+\.\d+\.\d+")}, ("sha", "branch", "version"))),
        "published": _optional(lambda row: _fields(row, {"sha": _sha,
            "version": lambda v: _text(v, r"\d+\.\d+\.\d+"),
            "tag": lambda v: _text(v, r"v\d+\.\d+\.\d+"), "id": _number},
            ("sha", "version", "tag", "id"))),
        "cycle_state": _enum("unknown", "idle", "planned"),
        "composition_available": _bool, "implementation_evidence_complete": _bool,
        "release_ready": _bool, "publication_authorized": _optional(_bool), "plan_ready": _bool,
        "blockers": _list(_enum(*_BLOCKERS)),
        "delivery": lambda row: _fields(row, {"observed": _enum("unknown"),
            "automatic_update_or_rollback": _bool}, ("observed", "automatic_update_or_rollback")),
        "target_version": _optional(lambda v: _text(v, r"\d+\.\d+\.\d+")),
        "validation": _validation,
        "included_commits": _list(lambda row: _fields(row,
            {"sha": _sha, "parents": _list(_sha)}, ("sha",))),
        "implementations": _list(implementation), "dependency_implementations": _list(implementation),
        "ci_archive": _list(lambda row: _fields(row, {"pr": _number, "head": _sha,
            "base": _sha, "ci_evidence": ci}, ("pr", "head", "base", "ci_evidence"))),
        "deferred_issues": _list(_number),
        "channel": lambda row: _fields(row, {"declared": _enum("stable", "qualification", "candidate", "pilot"),
            "policy_valid_for_target": _bool, "earned": _bool},
            ("declared", "policy_valid_for_target", "earned")),
        "final_release_checks_observed": _bool, "input_fingerprint": _digest,
        "transition": lambda row: _fields(row, {"history": _enum("unknown", "verified"),
            "changed": _bool, "notice_id": _optional(_digest), "human_delivery": _enum("unknown"),
            "recovered_skipped_summary": _bool}, ("history", "changed", "notice_id", "human_delivery"))},
        ("schema_version", "kind", "source", "published", "cycle_state", "composition_available",
         "implementation_evidence_complete", "release_ready", "plan_ready", "blockers", "delivery"))
    safe.update(repository=repository, public_scope=SCOPE)
    if safe["source"] is None and (safe["composition_available"] or safe["release_ready"]):
        _invalid()
    if "cycle_id" in report:
        safe["cycle_id"] = (_digest(report["cycle_id"]) if report.get("public_scope") == SCOPE
                            else cycle_digest(repository, report["cycle_id"]))
    if "input_digests" in report:
        if report.get("public_scope") == SCOPE:
            fixed = {key: _digest(report["input_digests"][key]) for key in rp._INPUTS}
            safe.update(input_digests=fixed, input_inventory_digest=_digest(report["input_inventory_digest"]))
        else:
            fixed, inventory = project_inputs(report["input_digests"])
            safe.update(input_digests=fixed, input_inventory_digest=inventory)
    safe["semantic_fingerprint"] = rp.semantic_fingerprint(safe)
    if safe["semantic_fingerprint"] != report.get("semantic_fingerprint"):
        _invalid()
    safe["message"] = _safe_message(safe)
    if "publisher" in report:
        publisher = _fields(report["publisher"], {"run_id": _number, "attempt": _number,
            "checkout_sha": _sha, "branch": _enum("main")}, ("run_id", "attempt", "checkout_sha", "branch"))
        safe["publisher"] = {**publisher, "digest": rp.digest(safe)}
    return safe
