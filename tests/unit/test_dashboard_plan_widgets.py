"""Виджеты пульта: что ждёт решения, что в работе, что продукт умеет."""
from pathlib import Path

from dashboard import build_data as dashboard


CAPMAP = """# Карта возможностей

## 1. Генерация

| Возможность | Состояние | Подтверждение |
|---|---|---|
| **Справка** | 🟢 Работает | `server/a.mjs` |
| Слайды | 🟡 Ограниченно | нет экспорта |
| Видео | ⬜ Не начато | — |

## 2. Доступ

| Возможность | Состояние | Подтверждение |
|---|---|---|
| Вход | 🟢 Работает | тест |

## Легенда

Просто текст без таблиц.
"""


def test_capabilities_found_in_architecture_folder_and_counted(tmp_path):
    path = tmp_path / "docs/architecture/CAPABILITY_MAP.md"
    path.parent.mkdir(parents=True)
    path.write_text(CAPMAP, encoding="utf-8")
    caps = dashboard.product_capabilities(tmp_path)
    assert caps["path"] == "docs/architecture/CAPABILITY_MAP.md"
    assert caps["totals"] == {"live": 2, "limited": 1, "not_started": 1, "forbidden": 0}
    gen, access = caps["sections"]
    assert gen["title"] == "Генерация" and access["title"] == "Доступ"
    assert gen["rows"][0] == {"name": "Справка", "state": "live", "proof": "server/a.mjs"}
    assert gen["counts"]["limited"] == 1


def test_capabilities_absent_without_map_or_state_rows(tmp_path):
    assert dashboard.product_capabilities(tmp_path) is None
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/capability-map.md").write_text("## Команды\n\n| a | b |\n|---|---|\n| x | 3 |\n", encoding="utf-8")
    assert dashboard.product_capabilities(tmp_path) is None


PLAN = {
    "goals": [{"id": "g1", "title": "Качество ответа", "status": "active"}],
    "work": [
        {"id": "w-later", "title": "Очередь", "status": "todo", "priority": "P0",
         "human_decision": "заметка к задаче в очереди"},
        {"id": "w-p1", "title": "Пути клиентов", "status": "in_progress", "priority": "P1", "goal": "g1",
         "human_decision": "ждём результатов проверки", "decision_by": "team"},
        {"id": "w-p0", "title": "Приёмка", "status": "in_progress", "priority": "P0", "goal": "g1"},
        {"id": "w-blocked", "title": "Поиск", "status": "blocked", "priority": "P0",
         "human_decision": "откуда брать права"},
        {"id": "w-done", "title": "Готово", "status": "done", "priority": "P0", "human_decision": "давно решено"},
        {"id": "w-wait", "title": "Бюджет", "status": "waiting_on_owner", "waiting_on": "сколько тратить"},
    ],
    "open_questions": [{"title": "Бэкап вне машины", "detail": "куда уносить копию", "to": "owner"},
                       {"title": "No Russian"}],
}


def test_work_now_lists_active_and_blocked_by_priority():
    rows = dashboard.work_now(PLAN, {"g1": "Качество ответа"})
    assert [r["id"] for r in rows] == ["w-p0", "w-blocked", "w-p1"]
    assert rows[0]["goal"] == "Качество ответа"
    assert rows[1]["blocked_by"] == "откуда брать права" and rows[0]["blocked_by"] is None


def test_decisions_split_owner_and_team_without_queue_notes():
    d = dashboard.open_decisions(PLAN)
    assert [x["work"] for x in d["team"]] == ["w-p1"]
    assert [x["title"] for x in d["owner"]] == ["Поиск", "Бюджет", "Бэкап вне машины"]
    assert d["owner"][1]["detail"] == "сколько тратить"


def test_build_exposes_widgets_and_points_capability_link_to_product_map(tmp_path):
    path = tmp_path / "docs/architecture/CAPABILITY_MAP.md"
    path.parent.mkdir(parents=True)
    path.write_text(CAPMAP, encoding="utf-8")
    assert dashboard.build(tmp_path)["product_capabilities"] is None  # пульт самого кита — без виджетов
    data = dashboard.build(tmp_path, standalone=True)
    assert data["product_capabilities"]["totals"]["live"] == 2
    spine = next(i for i in data["spine"] if i["key"] == "capability")
    assert spine["path"] == "docs/architecture/CAPABILITY_MAP.md" and spine["state"] == "filled"
    modal = data["modals"]["capability"]
    assert modal["sections"][0]["h"] == "Генерация · 1 из 3 в проде"
    assert {"name": "Слайды", "desc": "ограниченно — нет экспорта"} in modal["sections"][0]["list"]
