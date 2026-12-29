"""Parent-only переход от текущего audit к существующему intake (#1404).

Только композиция CLI: report получен в том же процессе, загрузчика отчётов нет.
Происхождение review удостоверяет внешний оператор; запись разрешают выбранные ID
и --apply. Оператор обеспечивает окно без параллельного писателя. Это не приёмка AC.
"""
import hashlib
from pathlib import Path

from ai_ops_kit.planning import candidate_intake, delivery_plan
from ai_ops_kit.shared import claim_provenance


def preview(rows, scope, requirements_hash, head, fingerprint, review_sha):
    """Работа по доказанному провалу либо явному запросу проверки; не приёмка."""
    candidates = []
    for row in rows:
        observed, cid = row["verification"], row["id"]
        gap = row.get("semantic_gap")
        if gap and gap["status"] != "reported":
            continue
        failed = (row["supplied_claim"] == "unmet" and row["acceptance"]["status"] == "not_accepted"
                  and observed["status"] == "failed" and observed.get("relevance") == "covers")
        verify = (row["supplied_claim"] == "undetermined" and observed["status"] == "not_checked"
                  and observed.get("follow_up") == "verification")
        if not (failed or verify):
            continue
        identity = [scope, cid, "verification"] if verify else [scope, cid]
        rationale = (f"{cid}: в предоставленном пакете нет наблюдения по критерию; "
                     f"независимый принимающий просит проверку: {observed['follow_up_reason']}. "
                     "Найти существующий либо добавить релевантный сценарий и выполнить его. "
                     "Отсутствие тестов или реализации в проекте не установлено." if verify else
                     f"{cid}: сценарий {observed['scenario']} не пройден (exit {observed['exit_code']}) "
                     f"в зафиксированной среде на {head}; повторить проверку после исправления. "
                     "Отсутствие реализации не установлено.")
        title = f"Проверить критерий {cid}" if verify else f"Исправить наблюдаемое нарушение критерия {cid}"
        if gap:
            title = f"Обеспечить проверку критерия {cid}" if verify else f"Реализовать критерий {cid}"
            rationale = (f"{cid}: независимый разбор прочитанного среза — {gap['reason']}. "
                         "Область: все удостоверенные неигнорируемые источники. "
                         "Это суждение принимающего, не автоматическое доказательство отсутствия кода во всём проекте.")
        candidates.append({"schema_version": 1, "kind": "CandidateWork",
            "id": "cand-audit-" + claim_provenance.digest(identity)[:48],
            "title": title,
            "type": "quality" if verify else "engineering", "owner_role": "qa" if verify else "engineer",
            "status": "draft", "active": False, "requires_human_decision": True,
            "source": "external-result-audit", "rationale": rationale,
            "audit_evidence": {"local_scope_sha256": scope, "criterion_id": cid,
                "requirements_sha256": requirements_hash, "head": head, "input_fingerprint": fingerprint,
                "review_sha256": review_sha, "follow_up_kind": "verification" if verify else "failed_behavior",
                "scenario": observed.get("scenario"), "source": observed.get("source"),
                "log_sha256": (observed.get("log") or {}).get("sha256")}})
    return candidates


def assess_gap(row, claim, files, current_tree, scope):
    """Суждение reviewer в полном прочитанном срезе; оси фактов оно не повышает."""
    if "gap" not in claim:
        return
    kind = claim["gap"]
    if kind not in ("implementation", "test"):
        raise ValueError("gap поддерживает только implementation или test")
    expected = {name: info.get("sha256") for name, info in files.items()}
    sources = scope.get("reviewed_sources")
    observed = row["verification"]
    eligible = ((kind == "implementation" and row["supplied_claim"] == "unmet"
                 and observed["status"] == "failed" and observed.get("relevance") == "covers")
                or (kind == "test" and row["supplied_claim"] == "undetermined"
                    and observed["status"] == "not_checked" and observed.get("follow_up") == "verification"))
    complete = (bool(expected) and all(expected.values()) and isinstance(sources, dict) and sources == expected
                and scope.get("collector_tree") == current_tree and isinstance(claim.get("reason"), str)
                and bool(claim["reason"].strip()))
    row["semantic_gap"] = {"kind": kind, "status": "reported" if eligible and complete else "unverified",
        "scope": "audited_nonignored_sources", "provenance": "operator_attested_review",
        "reason": claim.get("reason"), "automatically_verified": False,
        "source_inventory_sha256": claim_provenance.digest(sources) if complete else None}


def _existing_selection(plan, selected, report):
    """Только факт наличия прежней работы; не разрешение новых записей по stale."""
    by_id = {item.get("id"): item for item in delivery_plan.items(plan)}
    found = []
    for cid in selected:
        slug = candidate_intake._slug(cid)
        item = by_id.get(slug, {})
        trace = item.get("audit_evidence") or {}
        if (item.get("source") != "external-result-audit" or not isinstance(trace, dict)
                or trace.get("local_scope_sha256") != report["local_scope_sha256"]
                or trace.get("requirements_sha256") != report["requirements_sha256"]
                or trace.get("review_sha256") != report["evidence"]["sha256"]):
            return None
        found.append(slug)
    return {"to_add": [], "skipped_existing": found, "applied": False,
            "note": "Работы уже есть; актуальность прежнего провала этим не подтверждается."}


def _selected_candidates(report, selected):
    by_id = {candidate["id"]: candidate for candidate in report["candidate_preview"]}
    if report["evidence"]["binding_status"] != "matched" or not set(selected) <= by_id.keys():
        raise ValueError("выбранный кандидат не подтверждён свежим удостоверенным наблюдением")
    rows = {row["id"]: row for row in report["criteria"]}
    candidates = []
    for cid in selected:
        candidate = by_id[cid]
        trace = candidate["audit_evidence"]
        row = rows[trace["criterion_id"]]
        implementation = row["implementation"]
        located = implementation["status"] in ("located_quote", "located_absence")
        candidates.append({**candidate, "audit_evidence": {
            **trace, "base": report["base"], "criterion_text": row["text"],
            "completion_claim": dict(row["completion_claim"]),
            **({"semantic_gap": dict(row["semantic_gap"])} if "semantic_gap" in row else {}),
            "implementation": {"status": implementation["status"],
                               "source": implementation["source"] if located else None,
                               "quote_sha256": hashlib.sha256(implementation["quote"].encode()).hexdigest() if located else None},
            "command_sha256": hashlib.sha256(row["verification"]["command"].encode()).hexdigest()
                               if "command" in row["verification"] else None,
            "scenario_quote_sha256": hashlib.sha256(row["verification"]["quote"].encode()).hexdigest()
                                      if "quote" in row["verification"] else None,
            "verification_sha256": report["evidence"]["verification_sha256"],
            "verification": {key: row["verification"].get(key) for key in ("status", "relevance", "exit_code")},
            "acceptance": {"status": row["acceptance"]["status"],
                           "reviewer_sha256": hashlib.sha256(row["acceptance"]["reviewer"].encode()).hexdigest(),
                           "reviewed_at": report["evidence"].get("reviewed_at")},
            "context": row["verification"].get("context"),
            "observed_at": row["verification"].get("observed_at"),
            "identity_authority": "external_operator", "identity_automatically_verified": False,
            "queue_decision": "explicit-operator-selection"}})
    return candidates


def accept(root, selected, report, *, refresh, read_bytes, goal=None, apply=False):
    """Без --apply только dry-run; перед записью повторно читаются исходные основания.

    Если прошлая запись изменила входы среза, replay может только назвать уже имеющуюся
    работу с той же сохранённой привязкой, не создать новую по устаревшему наблюдению.
    """
    root = Path(root).resolve()
    if not selected or len(selected) != len(set(selected)):
        raise ValueError("нужны явно выбранные неповторяющиеся ID кандидатов")
    if report["evidence"]["provenance"] != "operator-attested":
        raise ValueError("перенос требует внешнего удостоверения происхождения review")
    try:
        plan_path = delivery_plan.plan_path(root)
        if not plan_path.is_relative_to(root) or plan_path.resolve() != plan_path:
            raise ValueError("план должен быть обычным файлом внутри проверенного проекта")
        original = read_bytes(plan_path)
        plan = delivery_plan.load(root, path=plan_path)
    except delivery_plan.PlanCorrupt as exc:
        raise ValueError("план не прочитан: " + str(exc)) from exc
    if plan is None or delivery_plan.validate(plan)["errors"]:
        raise ValueError("перенос требует существующего корректного плана проекта")
    try:
        candidates = _selected_candidates(report, selected)
    except ValueError:
        existing = _existing_selection(plan, selected, report)
        if existing is None:
            raise
        return {**existing, "audit_snapshot_scope": "before_plan_write"}
    preview = candidate_intake.accept_candidates(root, selected, candidates, goal=goal, apply=False)
    if (not apply or not preview["to_add"] or preview.get("error")
            or preview["skipped_no_goal"] or preview["skipped_collision"]):
        return {**preview, "audit_snapshot_scope": "before_plan_write"}
    current = refresh()
    candidates = _selected_candidates(current, selected)
    if (current["input_fingerprint"] != report["input_fingerprint"]
            or current["requirements_sha256"] != report["requirements_sha256"]
            or delivery_plan.plan_path(root) != plan_path or read_bytes(plan_path) != original):
        raise ValueError("входы или план изменились до записи — повторите анализ")
    result = candidate_intake.accept_candidates(root, selected, candidates, goal=goal, apply=True)
    return {**result, "audit_snapshot_scope": "before_plan_write"}
