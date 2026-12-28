"""Read-only catalog projection, independent of the HTML renderer."""
import copy
import json

import pytest

from dashboard.catalog import build_catalog


def test_owner_inventory_labels_follow_actual_rows(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/capability-map.md").write_text(
        "## Команды владельца\n| `go` | начать | direct | built |\n"
        "## Quality gates\n| `proof` | test | built (enforced) | Проверка |\n", encoding="utf-8")
    (tmp_path / "registry").mkdir()
    (tmp_path / "registry/agents.yaml").write_text(
        "agents:\n- {id: reader, domain: text, purpose: Чтение}", encoding="utf-8")
    result = build_catalog(tmp_path, {})
    assert result["catalog"] == [["Команды", "go", "", "начать"], ["Роли", "reader", "text", "Чтение"],
                                 ["Проверки", "proof", "Обязательная", "Проверка"]]
    assert result["quick"] == ["Команды", "Роли", "Проверки"]
    assert result["counts"] == [["1", "команда инструмента"], ["1", "роль"], ["1", "проверка"]]


def test_child_without_sources_does_not_inherit_parent_inventory(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/capability-map.md").write_text(
        "## Команды владельца\n| `go` | открыть | direct | built |", encoding="utf-8")
    result = build_catalog(tmp_path, {"standalone": True})
    assert result["catalog"] == result["counts"] == result["quick"] == []
    assert result["caps"] == "Нет данных"
    assert result["stages"] == ["Нет данных"] * 3


def test_child_states_keep_proof_and_do_not_invent_availability(tmp_path):
    (tmp_path / "map.md").write_text("Карта", encoding="utf-8")
    rows = [{"state": "limited", "name": "Поиск", "proof": "Только в архиве"},
            {"state": "forbidden", "name": "Запись"}]
    data = {"standalone": True, "product_capabilities": {
        "path": "map.md", "sections": [{"title": "Архив", "rows": rows}]}}
    result = build_catalog(tmp_path, data)
    assert result["catalog"][0] == ["Ограничены", "Поиск", "Архив", "Только в архиве"]
    assert result["quick"] == ["Ограничены", "Запрещены"]
    assert "Запись" not in result["feature"]


def test_configured_manifest_only_exports_catalog_fields(tmp_path):
    directory = tmp_path / ".ai/project/product-console"
    directory.mkdir(parents=True)
    profile = {"catalog": {"title": "Каталог", "path": "list.json", "items_key": "items", "name_key": "title",
                           "description_key": "usage", "group_key": "kind", "status_key": "state"}}
    (directory / "sources.json").write_text(json.dumps(profile), encoding="utf-8")
    item = {"title": "График", "usage": "Сравнение", "kind": "Отчёты", "state": "проба",
            "id": "graph", "internal": "not for export"}
    (tmp_path / "list.json").write_text(json.dumps({"items": [item]}), encoding="utf-8")
    data = {"standalone": True, "spine": [{"key": "capability", "path": "list.json", "state": "catalog"}]}
    from dashboard.build_data import child_sources
    data["modals"] = {"capability": child_sources(tmp_path)["catalog_modal"]}
    result = build_catalog(tmp_path, data)
    assert result["catalog"] == [["Отчёты", "График", "проба", "Сравнение"]]
    assert "graph" not in json.dumps(result)
    assert result["quick"] == [""]
    assert result["catPath"] == "list.json"


def test_roadmap_uses_project_path_and_preserves_details(tmp_path):
    (tmp_path / "plan.md").write_text(
        "## Сейчас\n- `a` — **Проверить.** Вручную\n## Следующий результат\nИтог\n"
        "## Дальше\n- [Отчёт](docs/report.md)\n## На паузе\n- Поиск", encoding="utf-8")
    from ai_ops_kit.planning import roadmap
    (tmp_path / ".ai-ops.yaml").write_text(
        "product_operating_model:\n  paths:\n    roadmap: plan.md\n", encoding="utf-8")
    (tmp_path / "ROADMAP.md").write_text("## Сейчас\n- Лишнее", encoding="utf-8")
    data = {"spine": [{"key": "roadmap", "path": roadmap.roadmap_rel(tmp_path)}]}
    result = build_catalog(tmp_path, data)
    assert result["stages"] == ["Проверить", "Итог", "Отчёт"]
    assert result["route"][0] == ["Сейчас", "Проверить", "", "Проверить. Вручную"]
    assert result["route"][-1] == ["На паузе", "Поиск", "", ""]


@pytest.mark.parametrize("path", ["../external.md", "link.md"])
def test_roadmap_cannot_escape_project(tmp_path, path):
    root = tmp_path / "child"
    root.mkdir()
    outside = tmp_path / "external.md"
    outside.write_text("## Сейчас\n- Закрытые данные", encoding="utf-8")
    if path == "link.md":
        try:
            (root / path).symlink_to(outside)
        except OSError:
            pytest.skip("Symlinks unavailable")
    assert build_catalog(root, {"spine": [{"key": "roadmap", "path": path}]})["route"] == []


def test_broken_registry_keeps_other_sources_unchanged(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/capability-map.md").write_text("## Команды владельца\n", encoding="utf-8")
    (tmp_path / "registry").mkdir()
    path = tmp_path / "registry/agents.yaml"
    path.write_bytes(b"agents: [")
    data = {"roadmap": [{"key": "now", "items": ["Проверка"]}]}
    before = copy.deepcopy(data)
    result = build_catalog(tmp_path, data)
    assert result["route"] == [["Сейчас", "Проверка", "", ""]]
    assert result["counts"] == []
    assert path.read_bytes() == b"agents: ["
    assert data == before
