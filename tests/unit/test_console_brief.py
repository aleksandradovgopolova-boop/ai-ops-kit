"""Контракт общего обзора продукта для автономной и основной страницы."""

from copy import deepcopy
import json

import pytest

from dashboard.brief import build_brief


def test_current_goal_blocker_and_team_question(tmp_path):
    data = {
        "product_name": "Пример", "channel": "candidate", "version": "1.1",
        "goals": {"titles": {"a": "Сократить время поиска"}},
        "current_focus": {"id": "a", "outcomes": [
            {"key": "Есть фильтры", "done": True}, {"key": "Поиск быстрее", "done": False}]},
        "work_now": [{"title": "Опрос", "status": "blocked", "blocked_by": "Нужна выборка"}],
        "decisions": {"owner": [], "team": [{"title": "Кого пригласить?", "detail": "Согласовать выборку"}]},
    }
    before = deepcopy(data)
    brief = build_brief(tmp_path, data)
    assert brief["focus"] == "Сократить время поиска"
    assert brief["nowShort"] == "Опрос" and brief["risk"] == "Нужна выборка"
    assert brief["wonShort"] == "Есть фильтры" and "Осталось подтвердить" in brief["gap"]
    assert brief["ask"] == "Кого пригласить?" and brief["audience"] == "Решение команды продукта"
    assert brief["version"] == "1.1" and brief["release"] == "Публикация не подтверждена"
    assert before == data and not list(tmp_path.iterdir())


@pytest.mark.parametrize("bad", [None, [], {"metrics": {"observations": True}, "decisions": "error"}])
def test_no_source_is_not_zero_or_green(tmp_path, bad):
    brief = build_brief(tmp_path, bad)
    assert brief["connectedUsers"]["count"] is None
    assert brief["ask"] == "Вопросы недоступны"
    assert brief["metrics"][0][1] == "Нет данных"
    assert len(brief["eng"]) == 3
    assert all(len(row) == 11 and row[1] == "caution" for row in brief["eng"])


def test_zero_measured_and_missing_are_distinct(tmp_path):
    data = {"outcome_coverage": {"numerator": 0, "denominator": 5},
            "metrics": {"observations": {"aggregate": {"median_intent_to_verified": "2m09s"}}},
            "decisions": {"owner": [], "team": []}}
    brief = build_brief(tmp_path, data)
    assert [m[1] for m in brief["metrics"]] == ["0 из 5", "2 мин 09 с"]
    assert brief["ask"] == "Открытых вопросов нет"
    data["outcome_coverage"]["denominator"] = 0
    assert len(build_brief(tmp_path, data)["metrics"]) == 1


def test_only_current_run_and_local_evidence_are_linked(tmp_path):
    url = "https://github.com/org/example/actions/runs/12"
    tech = {"head": "a" * 40, "state": "green", "label": "Проверено",
            "sources": [{"name": "CI", "url": url}, {"url": url + "?owner=hidden"},
                        {"url": url.replace("example", "hidden")}]}
    data = {"repo": {"owner": "org", "name": "example"}, "recent_changes": [{"sha": "a" * 40}],
            "metrics": {"delivery_evidence": {"tech": tech, "release": {
                "tag": "v1", "published_at": "2026-11-01", "notes": "hidden"}}},
            "spine": [{"title": "План", "path": "docs/plan.md"}, {"title": "Файл", "path": "../hidden"}],
            "live_metrics": {"users": ["hidden"]}, "issues": [{"body": "hidden"}]}
    brief = build_brief(tmp_path, data)
    assert brief["eng"][1][10] == [["CI", url]] and brief["eng"][1][1] == "known"
    assert brief["release"] == "Опубликована v1"
    assert brief["evidence"] == [["План", "docs/plan.md"]]
    assert "hidden" not in json.dumps(brief)
    tech["head"] = "b" * 40
    stale = build_brief(tmp_path, data)["eng"][1]
    assert stale[1] == "caution" and stale[10] == []


def test_metrics_document_lists_names_without_inventing_values(tmp_path):
    data = {"modals": {"metrics": {"sections": [
        {"h": "Утверждённые метрики", "body": "1. Время поиска.\n2. Доля ответов.\nДругое"},
        {"h": "Owners", "body": "1. hidden"}]}}}
    rows = build_brief(tmp_path, data)["metrics"]
    assert [r[:2] for r in rows] == [["Время поиска", "Нет замера"], ["Доля ответов", "Нет замера"]]


def test_overview_keeps_metric_names_and_does_not_infer_active_goal(tmp_path):
    data = {"current_focus": {"id": "unresolved"}, "roadmap": [{"key": "now", "items": ["Чужая цель"]}],
            "product_metric_definitions": [{"name": "Время настройки"}]}
    brief = build_brief(tmp_path, data)
    assert brief["focus"] != "Чужая цель"
    assert brief["metrics"][0][:2] == ["Время настройки", "Нет замера"]


def test_coverage_history_never_projects_success_into_the_past(tmp_path, monkeypatch):
    import subprocess
    from dashboard.brief import coverage_history

    def git(args, **options):
        assert options["cwd"] == tmp_path and options["timeout"] == 3
        return {"rev-parse": "tree", "ls-tree": "a/blueprint.yaml",
                "log": "2026-02-02 " + "a"*40 + "\n2026-02-01 " + "b"*40}[args[1]]

    monkeypatch.setattr(subprocess, "check_output", git)
    data = {"outcome_coverage": {"numerator": 0, "denominator": 1}}
    brief = {"basis": "a"*40}
    assert coverage_history(tmp_path, data, brief)["trend"]["points"][0] == ["2026-02-01", "b"*40, 0]
    data["outcome_coverage"]["numerator"] = 1
    assert coverage_history(tmp_path, data, brief) == {}


def test_summary_prioritizes_pending_decision_and_preserves_full_constraint(tmp_path):
    question = "Выбрать способ проверки; оплату отдельно согласовать с владельцем"
    brief = build_brief(tmp_path, {
        "decisions": {"owner": [{"detail": "Снято ожидание ответа"}, {"detail": question}]},
        "metrics": {"tech_dimensions": [{"key": "architecture", "label": "Архитектура",
                                         "state": "green", "detail": "Проверены связи"}]},
        "current_focus": {"outcomes": [{"key": "source_check", "done": True}]}})
    assert brief["ask"] == "Выбрать способ проверки"
    assert brief["why"] == "оплату отдельно согласовать с владельцем"
    assert brief["question"] == question
    assert brief["eng"][0][2] == "Правила соблюдены"
    assert brief["win"] == "Подтверждено критериев цели · 1 из 1"


def test_remaining_questions_exclude_withdrawn_and_selected(tmp_path):
    decisions = {"owner": [{"detail": "Снято ожидание ответа"}],
                 "team": [{"title": "Кого пригласить?"}, {"title": "Когда начать?"}]}
    brief = build_brief(tmp_path, {"decisions": decisions})
    assert brief["ask"] == "Кого пригласить?" and brief["audience"] == "Решение команды продукта"
    assert brief["remaining"] == {"owner": [], "team": [1]}
    decisions["owner"].extend([{"title": "Есть бюджет?"}, {"title": "Кто отвечает?"}])
    brief = build_brief(tmp_path, {"decisions": decisions})
    assert brief["ask"] == "Есть бюджет?"
    assert brief["remaining"] == {"owner": [2], "team": [0, 1]}


def test_overview_counts_measured_outcomes_even_when_target_is_missed(tmp_path):
    from ai_ops_kit.intelligence import knowledge_graph, product_scorecard
    from dashboard.build_data import kit_outcome_coverage

    feature = tmp_path / "features" / "search"
    feature.mkdir(parents=True)
    (feature / "blueprint.yaml").write_text(json.dumps({
        "schema_version": 1, "kind": "feature-blueprint",
        "feature": {"id": "search", "name": "Search", "current_stage": "delivery"},
        "links": {"decision": "ep-1", "built_by": 100}, "artifacts": {}}), encoding="utf-8")
    for path, payload in [
        ("decisions/registry.yaml", {"kind": "decision-registry", "episodes": [{"id": "ep-1", "decision": "Search"}]}),
        ("history/plan-history.yaml", {"kind": "plan-history", "work": [{"id": "w", "pr": 100, "title": "Search"}]}),
    ]:
        file = tmp_path / path
        file.parent.mkdir()
        file.write_text(json.dumps(dict(payload, schema_version=1)), encoding="utf-8")
    graph = knowledge_graph.build_graph(tmp_path)
    for target, count in (("unknown", 0), ("no", 1)):
        (feature / "outcome-readout.yaml").write_text(json.dumps({
            "schema_version": 1, "kind": "OutcomeReadout", "feature": "search",
            "measured": {"value": 3}, "target_met": target}), encoding="utf-8")
        score = product_scorecard.evidence_backed_outcome_rate(graph, tmp_path)
        coverage = kit_outcome_coverage(tmp_path)
        assert score["numerator"] == count
        assert coverage == {"numerator": count, "denominator": 1}
        brief = build_brief(tmp_path, {"outcome_coverage": coverage})
        assert brief["metrics"][0][1] == f"{count} из 1"
