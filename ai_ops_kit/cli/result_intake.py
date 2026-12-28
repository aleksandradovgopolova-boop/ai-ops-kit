"""Parent-only переход от текущего audit к существующему intake (#1404).

Только композиция CLI: report получен в том же процессе, загрузчика отчётов нет.
Происхождение review удостоверяет внешний оператор; запись разрешают выбранные ID
и --apply. Оператор обеспечивает окно без параллельного писателя. Это не приёмка AC.
"""
import hashlib
from pathlib import Path

from ai_ops_kit.planning import candidate_intake, delivery_plan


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
            "implementation": {"status": implementation["status"],
                               "source": implementation["source"] if located else None,
                               "quote_sha256": hashlib.sha256(implementation["quote"].encode()).hexdigest() if located else None},
            "command_sha256": hashlib.sha256(row["verification"]["command"].encode()).hexdigest(),
            "scenario_quote_sha256": hashlib.sha256(row["verification"]["quote"].encode()).hexdigest(),
            "verification_sha256": report["evidence"]["verification_sha256"],
            "verification": {key: row["verification"][key] for key in ("status", "relevance", "exit_code")},
            "acceptance": {"status": row["acceptance"]["status"],
                           "reviewer_sha256": hashlib.sha256(row["acceptance"]["reviewer"].encode()).hexdigest(),
                           "reviewed_at": report["evidence"].get("reviewed_at")},
            "context": row["verification"]["context"],
            "observed_at": row["verification"]["observed_at"],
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
