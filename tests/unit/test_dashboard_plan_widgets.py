"""Виджеты пульта: что ждёт решения, что в работе, что продукт умеет."""
from pathlib import Path

import pytest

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


def _repo(tmp_path, deploy=True):
    import subprocess
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", "https://github.com/Org/app.git"], check=True)
    if deploy:
        (tmp_path / ".github/workflows").mkdir(parents=True)
        (tmp_path / ".github/workflows/deploy.yml").write_text("name: deploy\n", encoding="utf-8")


def _run(name, conclusion="success", status="completed", sha="h" * 40, rid=1, path=None, when="2026-12-04T10:00:00Z"):
    return {"id": rid, "name": name, "status": status, "conclusion": conclusion, "head_sha": sha, "head_branch": "main",
            "event": "push", "path": path or f".github/workflows/{name}.yml", "html_url": f"https://x/{rid}",
            "run_attempt": 1, "updated_at": when}


def test_pulse_tech_green_red_and_pending(tmp_path):
    _repo(tmp_path, deploy=False)
    head = "h" * 40
    gh = lambda runs: (lambda root, slug, path, coll=None: runs)
    green = dashboard.child_pulse(tmp_path, github=gh([_run("ci", rid=1), _run("lint", rid=2), _run("ci", "failure", rid=0)]), head=head)
    assert green["tech"]["state"] == "green" and green["tech"]["label"] == "main зелёный · 2 из 2 проверок"
    red = dashboard.child_pulse(tmp_path, github=gh([_run("ci", "failure", rid=3), _run("lint", rid=2)]), head=head)
    assert red["tech"]["state"] == "red" and "ci" in red["tech"]["label"]
    pend = dashboard.child_pulse(tmp_path, github=gh([_run("ci", None, "in_progress", rid=3)]), head=head)
    assert pend["tech"]["state"] == "yellow"
    assert green["deploy"] is None  # нет deploy.yml — о выкатке молчим


@pytest.mark.parametrize("conclusion,status,state,detail", [
    ("cancelled", "completed", "yellow", "отменено 1"),
    (None, "queued", "yellow", "ожидает 1"),
    (None, "completed", "unknown", "без результата 1"),
    ("action_required", "completed", "unknown", "без результата 1"),
])
def test_pulse_unfinished_results_do_not_claim_failure_or_success(tmp_path, conclusion, status, state, detail):
    _repo(tmp_path, deploy=False)
    run = _run("ci", conclusion, status)
    tech = dashboard.child_pulse(tmp_path, github=lambda *args: [run], head="h" * 40)["tech"]
    assert tech["state"] == state
    assert "упало:" not in tech["label"] and "зелёный" not in tech["label"]
    assert detail in tech["detail"] and "упало 0" in tech["detail"]
    if status == "queued":
        assert "ожидают запуска" in tech["label"] and "идёт 0" in tech["detail"]


@pytest.mark.parametrize("conclusion", ["failure", "timed_out", "startup_failure"])
def test_pulse_real_failure_remains_red_next_to_cancelled(tmp_path, conclusion):
    _repo(tmp_path, deploy=False)
    runs = [_run("ci", conclusion), _run("lint", "cancelled", rid=2)]
    tech = dashboard.child_pulse(tmp_path, github=lambda *args: runs, head="h" * 40)["tech"]
    assert tech["state"] == "red" and tech["label"] == "упало: ci"
    assert "упало 1" in tech["detail"] and "отменено 1" in tech["detail"]


def test_pulse_newer_success_supersedes_cancelled_run(tmp_path):
    _repo(tmp_path, deploy=False)
    runs = [_run("ci", "cancelled", rid=1), _run("ci", rid=2)]
    tech = dashboard.child_pulse(tmp_path, github=lambda *args: runs, head="h" * 40)["tech"]
    assert tech["state"] == "green" and tech["label"] == "main зелёный · 1 из 1 проверок"
    assert tech["sources"] == [{"name": "ci", "url": "https://x/2", "attempt": 1}]


def test_pulse_cancelled_latest_attempt_does_not_reuse_old_success_or_write(tmp_path):
    _repo(tmp_path, deploy=False)
    old = _run("ci")
    latest = dict(_run("ci", "cancelled"), run_attempt=2)
    # Последняя попытка действительно поступила в collector; step evidence отсутствует.
    runs = [latest, old]
    calls = []
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    def github(root, slug, path, collection):
        calls.append((root, slug, path, collection))
        return runs

    tech = dashboard.child_pulse(tmp_path, github=github, head="h" * 40)["tech"]
    assert tech["state"] == "yellow" and "отменены" in tech["label"]
    assert "прошло 0" in tech["detail"] and "отменено 1" in tech["detail"]
    assert tech["sources"] == [{"name": "ci", "url": "https://x/1", "attempt": 2}]
    assert len(calls) == 1 and calls[0][3] == "workflow_runs"
    assert before == {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_pulse_deploy_states(tmp_path):
    _repo(tmp_path)

    def gh(deploys):
        def call(root, slug, path, coll=None):
            return deploys if "deploy.yml" in path else []
        return call
    ok = dashboard.child_pulse(tmp_path, github=gh([_run("deploy", rid=5)]), head="h" * 40, behind=0)
    assert ok["deploy"]["state"] == "green" and ok["deploy"]["label"].startswith("на проде текущий main")
    behind = dashboard.child_pulse(tmp_path, github=gh([_run("deploy", rid=5)]), head="h" * 40, behind=3)
    assert behind["deploy"]["state"] == "yellow" and "3" in behind["deploy"]["label"]
    failed = dashboard.child_pulse(tmp_path, github=gh([_run("deploy", rid=5), _run("deploy", "failure", rid=6)]),
                                   head="h" * 40, behind=0)
    assert failed["deploy"]["state"] == "red"
    assert ok["tech"]["state"] == "unknown"  # проверок для HEAD нет — не зелёный


def test_github_unavailable_gives_honest_unknown(tmp_path):
    _repo(tmp_path)

    def boom(*a, **k):
        raise OSError("no network")
    out = dashboard.child_pulse(tmp_path, github=boom, head="h" * 40)
    assert out["tech"]["state"] == "unknown" and out["deploy"] is None
