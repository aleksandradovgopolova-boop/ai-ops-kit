"""Измерения пульта в Chrome с локальными данными и установленным браузером."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from time import monotonic
from urllib.parse import unquote

import pytest

from dashboard import build_data

ROOT = Path(__file__).resolve().parents[2]
RELEASE_NOTE = "Проверенный пункт описания опубликованной версии"
REPO_URL = "https://github.com/aleksandradovgopolova-boop/ai-ops-kit"
RELEASE_URL = REPO_URL + "/releases/tag/v4.15.0"
NEXT_SHA = "b" * 40
NEXT_NOTE = "Новое изменение из плана"
NEXT_PATH = "newsfragments/demo.feat.md"
ARTIFACTS = {"vision", "strategy", "capability", "discovery", "roadmap", "backlog", "metrics", "passport"}


@pytest.fixture(scope="module")
def dashboard_data():
    # Owner-layout fixtures независимы от закрытого публичного экспорта.
    saved = {
        "repo": {"owner": "aleksandradovgopolova-boop", "name": "ai-ops-kit", "blob_base": REPO_URL + "/blob/main"},
        "roadmap": [{"key": key, "label": label, "items": ["Проверить пользовательский сценарий"], "total": 1}
                    for key, label in (("now", "Сейчас"), ("next", "Дальше"), ("later", "Позже"))],
        "metrics": {"delivery_evidence": {"tech": {"state": "unknown", "label": "Проверки не получены"}}},
        "passport_sections": [{"name": "Целевая аудитория", "label": "Для кого продукт", "state": "known",
                              "source": ".ai/project/context/product/PRODUCT_PASSPORT.md",
                              "value": "product-team · продуктовые команды"}],
        "issues": [{"id": 123, "title": "Проверить сценарий", "kind": "task", "kind_ru": "задача"}],
        "next_action": {"state": "known", "source": "planning/plan.yaml", "report": {
            "next_best": {"id": "fixture-work", "title": "Сверить результат", "why": ["Текущая цель"]}, "ready": []}},
    }
    focus = {"id": "active-goal", "total": 2, "reached": 1, "outcomes": [{"key": "Приёмка пройдена", "done": True}]}
    road = saved["roadmap"]
    for horizon in road:
        horizon["items"] = horizon["items"] + ["Подробное описание ожидаемого результата " * 8] * 15
        horizon["total"] = len(horizon["items"])
    release = {
        "blockers": ["final_release_evidence_required"],
        "delivery": {"observed": "unknown"},
        "source": {"sha": NEXT_SHA}, "target_version": "4.15.1",
        "message": {"summary": "Подготовка следующего выпуска", "next": ["Проверить состав"]},
        "implementations": [{"pr": 1000 + i, "merge_sha": "a" * 40, "ci_observed": True} for i in range(48)],
    }
    delivery = saved["metrics"]["delivery_evidence"]
    delivery["release"] = {"tag": "v4.15.0", "published_at": "2026-11-26T08:00:00Z",
                           "url": RELEASE_URL, "notes": f"#### Что вошло\n\nОписание выпуска.\n\n- {RELEASE_NOTE} #1510 [описание]({REPO_URL}/pull/1434)"}
    with pytest.MonkeyPatch.context() as patch:
        # Внешние источники и вычисляемые процессы заменяем известным снимком.
        sources = {"delivery_evidence": delivery, "repo_slug": saved["repo"], "passport": saved["passport_sections"],
                   "open_issues": saved["issues"], "next_action": saved["next_action"], "recent_changes": [],
                   "current_focus": focus, "roadmap": road}
        for key, value in sources.items():
            patch.setattr(build_data, key, lambda _, value=value: value)
        data = build_data.build(ROOT, release_plan=release)
    data["upcoming_release_notes"] = {"target_version": release["target_version"], "source_sha": NEXT_SHA,
                                      "entries": [{"kind": "feat", "text": NEXT_NOTE, "path": NEXT_PATH}]}
    return data


def measure_in_chrome(chrome, path, width, height, probe=None):
    """CDP по локальной паре дескрипторов; порт, WebDriver и сетевой сервер не нужны."""
    if probe is None:
        probe = (ROOT / "tests/fixtures/dashboard/viewport.js").read_text(encoding="utf-8")
    # Chrome читает команды из fd 3 и пишет события/ответы в fd 4. Переносим
    # дескриптор в дочернем интерпретаторе, не меняя fd процесса pytest/xdist.
    start = ("import os,sys; fd=int(sys.argv[1]); os.dup2(fd,3); os.dup2(fd,4); "
             "os.execv(sys.argv[2], sys.argv[2:])")
    client, child = socket.socketpair()
    with client, child, subprocess.Popen(
        [sys.executable, "-c", start, str(child.fileno()), chrome, "--headless", "--disable-gpu",
         "--disable-background-networking", "--disable-component-update", "--disable-sync", "--no-first-run",
         "--remote-debugging-pipe", "--host-resolver-rules=MAP * ~NOTFOUND", f"--user-data-dir={path.parent / 'profile'}"],
        pass_fds=(child.fileno(),), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ) as browser:
        child.close()
        buffer = bytearray()
        serial = 0
        session = {}

        def call(method, *, timeout=15, **params):
            nonlocal serial
            serial += 1
            message = dict(id=serial, method=method, params=params, **session)
            deadline = monotonic() + timeout
            client.settimeout(timeout)
            client.sendall(json.dumps(message).encode() + b"\0")
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Chrome не ответил на {method} за {timeout} с")
                if 0 not in buffer:
                    client.settimeout(remaining)
                    chunk = client.recv(65536)
                    if not chunk:
                        raise RuntimeError(f"Chrome завершился во время {method}")
                    buffer.extend(chunk)
                    continue
                raw, _, tail = buffer.partition(b"\0")
                buffer[:] = tail
                reply = json.loads(raw)
                if reply.get("id") == serial:
                    assert "error" not in reply, reply
                    return reply["result"]

        try:
            # Первый ответ включает холодный старт Chrome на runner.
            target = call("Target.createTarget", timeout=60, url="about:blank")
            session.update(call("Target.attachToTarget", targetId=target["targetId"], flatten=True))
            call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)
            call("Network.enable")
            call("Network.setBlockedURLs", urls=["http://*", "https://*"])
            call("Page.navigate", url=path.as_uri())
            measured = call("Runtime.evaluate", expression=probe, returnByValue=True, awaitPromise=True)
            assert "exceptionDetails" not in measured, measured
            return measured["result"]["value"]
        finally:
            browser.terminate()


def render_dashboard(work, data, width, height, probe=None):
    chrome = next((p for name in ("google-chrome", "chromium", "chromium-browser",
                                  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
                   if (p := shutil.which(name))), None)
    if not chrome:
        if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_OS") == "Linux":
            pytest.fail("На Linux runner отсутствует Chrome для проверки пульта")
        pytest.skip("Для проверки раскладки требуется установленный Chrome или Chromium")
    page_file = work / "dashboard.html"
    shutil.copyfile(ROOT / "dashboard/index.html", page_file)
    assert build_data.sync_snapshot(page_file, data) == 1
    result = measure_in_chrome(chrome, page_file, width, height, probe)
    assert result["viewport"] == [width, height]
    return result


@pytest.mark.parametrize("width,height", [(1280, 720), (1101, 680), (390, 844), (844, 390)])
def test_public_view_renders_aggregates_without_owner_links_or_raw_refresh(tmp_path, width, height):
    from dashboard.public_snapshot import project
    safe = project({"version": "4.22.1", "goals": {"total": 9, "achieved": 4, "active": 3, "paused": 2},
                    "issues": [{"title": "Demo Workspace 7E91", "url": "https://internal.invalid/private"}],
                    "generated_at": "2027-01-01T10:00:00Z"})
    probe = """(async()=>{
      while(document.readyState!=="complete")await new Promise(r=>setTimeout(r,20));
      return {viewport:[innerWidth,innerHeight],text:document.querySelector('main').textContent,
        links:[...document.querySelectorAll('main a')].map(a=>a.href),
        refresh:document.querySelector('#github-refresh').hidden,
        heading:document.title,
        fits:[...document.querySelectorAll('main section')].every(box=>{
          const b=box.getBoundingClientRect();
          return [...box.querySelectorAll('h2,p')].every(child=>{
            const r=child.getBoundingClientRect();
            return r.top>=b.top&&r.bottom<=b.bottom&&r.left>=b.left&&r.right<=b.right;
          });
        }),
        overlaps:[...document.querySelectorAll('main section')].some((box,i,boxes)=>{
          const b=box.getBoundingClientRect();
          return boxes.slice(i+1).some(other=>{
            const r=other.getBoundingClientRect();
            return Math.min(b.right,r.right)-Math.max(b.left,r.left)>1&&
              Math.min(b.bottom,r.bottom)-Math.max(b.top,r.top)>1;
          });
        }),
        horizontalOverflow:document.documentElement.scrollWidth>innerWidth,
        hiddenDetails:document.querySelectorAll('main [hidden],main [data-modal],#detail-store').length,
        canonicalRows:document.querySelectorAll('#brief-rows>.overviewRow').length,
        artifactCards:document.querySelectorAll('main .spine>.node').length,
        textOverflow:[...document.querySelectorAll('main .step>b,main .step>p,main .engineRow>span,main .engineRow>strong,main .artifact-label')].some(e=>e.clientWidth>0&&e.scrollWidth>e.clientWidth+1),
        innerOverlap:[...document.querySelectorAll('main .step,main .engineRow,main .stats,main .kpi,main .node')].some(box=>{
          const children=[...box.children].filter(e=>e.getBoundingClientRect().width&&e.getBoundingClientRect().height);
          return children.some((child,i)=>children.slice(i+1).some(other=>{
            const a=child.getBoundingClientRect(),b=other.getBoundingClientRect();
            return Math.min(a.right,b.right)-Math.max(a.left,b.left)>1&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1;
          }));
        })};
    })()"""
    result = render_dashboard(tmp_path, safe, width, height, probe)
    assert result["fits"] and not result["overlaps"] and not result["horizontalOverflow"]
    assert not result["innerOverlap"] and not result["hiddenDetails"] and not result["textOverflow"]
    assert result["canonicalRows"] == 3 and result["artifactCards"] == 8
    assert result["heading"] == "Публичная сводка AI Ops Kit"
    assert "Всего · 9" in result["text"] and "Достигнуто · 4" in result["text"]
    assert "Нет данных" in result["text"] and "Готовность выпуска подтверждена." not in result["text"]
    assert "Demo Workspace" not in result["text"] and result["refresh"]
    assert set(result["links"]) == {REPO_URL + "/blob/main/" + path for path in
                                    ("VISION.md", "ROADMAP.md", "docs/capability-map.md")}
    for title in ("Текущая цель", "Главный риск", "Нужно ваше решение", "Инженерное здоровье", "Артефакты"):
        assert title in result["text"]


def test_public_view_accepts_newer_json_after_embedded_snapshot(tmp_path, monkeypatch):
    from dashboard.public_snapshot import project
    safe = project({"version": "4.22.1", "goals": {"total": 9}})
    newer = dict(safe, goals={**safe["goals"], "total": 10})
    source = (ROOT / "dashboard/index.html").read_text(encoding="utf-8")
    fetch = "<script>window.fetch=()=>Promise.resolve({ok:true,json:async()=>(" + json.dumps(newer) + ")});</script>"
    root = tmp_path / "source"
    (root / "dashboard").mkdir(parents=True)
    (root / "dashboard/index.html").write_text(source.replace("<script>", fetch + "<script>", 1), encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", root)
    work = tmp_path / "browser"
    work.mkdir()
    probe = """(async()=>{
      while(document.readyState!=="complete")await new Promise(r=>setTimeout(r,20));
      return {viewport:[innerWidth,innerHeight],text:document.querySelector('main').textContent};
    })()"""
    result = render_dashboard(work, safe, 1280, 720, probe)
    assert "Всего · 10" in result["text"] and "Всего · 9" not in result["text"]


@pytest.fixture(scope="module", params=[
    pytest.param((1101, 680, True), id="1101x680"), pytest.param((1280, 720, True), id="1280x720"),
    pytest.param((1366, 600, True), id="1366x600"), pytest.param((1280, 600, True), id="1280x600"),
    pytest.param((1440, 800, True), id="1440x800"), pytest.param((1920, 1080, True), id="1920x1080"),
    pytest.param((844, 390, True), id="844x390"), pytest.param((320, 568, True), id="320x568"),
    pytest.param((390, 844, True), id="390x844"), pytest.param((320, 640, True), id="320x640"),
    pytest.param((1101, 680, False), id="1101x680-no-focus"),
])
def page(request, tmp_path_factory, dashboard_data):
    width, height, with_focus = request.param
    data = dashboard_data if with_focus else dict(dashboard_data, current_focus=None)
    result = render_dashboard(tmp_path_factory.mktemp("dashboard-browser"), data, width, height)
    assert "focus-block" in result["panels"]
    return result


def assert_overview_fits(page):
    assert page["document"] == page["viewport"]
    assert page["footer"]
    assert {"Пульс продукта", "overview", "plan", "Следующий выпуск", "Артефакты продукта"} <= set(page["panels"])
    assert not page["boxes"], page["boxes"]
    assert not page["overlaps"], page["overlaps"]
    assert not page["clipped"], page["clipped"]


def test_overview_fits_one_viewport(page):
    assert_overview_fits(page)


def assert_metric_columns(metrics, *, with_north_star):
    row, north, tiles = (metrics[key] for key in ("row", "north", "tiles"))
    assert row["width"] > 0
    assert metrics["northHidden"] != with_north_star
    assert len(metrics["cards"]) == 3
    if with_north_star:
        assert north["width"] > 0
        assert abs(north["left"] - row["left"]) < 1
        assert 1.9 < tiles["width"] / north["width"] < 2.05
        assert north["right"] < tiles["left"]
    else:
        assert north["width"] == 0
        assert abs(tiles["left"] - row["left"]) < 1
        assert abs(tiles["width"] - row["width"]) < 1
    assert abs(tiles["right"] - row["right"]) < 1
    cards = metrics["cards"]
    assert max(card["width"] for card in cards) - min(card["width"] for card in cards) < 1
    assert abs(cards[0]["left"] - tiles["left"]) < 1
    assert abs(cards[-1]["right"] - tiles["right"]) < 1
    assert all(abs(card["top"] - cards[0]["top"]) < 1 for card in cards)


def test_parent_metrics_keep_north_star_and_three_tiles(page):
    if page["viewport"][0] > 1100:
        assert_metric_columns(page["metrics"], with_north_star=True)
    else:
        assert page["metrics"]["summaryVisible"]


@pytest.mark.parametrize("width,height", [(1101, 680), (1280, 720), (1536, 864), (1920, 1080), (768, 1024), (390, 844)])
def test_child_metric_definitions_use_full_panel_width(tmp_path, dashboard_data, width, height):
    names = ["Время сборки", "Доля без ручных исправлений", "Количество дашбордов"]
    data = dict(dashboard_data, standalone=True, live_metrics=None,
                product_metric_definitions=[{"id": str(i), "name": name, "state": "unmeasured", "value": None}
                                            for i, name in enumerate(names)])
    page = render_dashboard(tmp_path, data, width, height)
    assert_overview_fits(page)
    assert not page.get("error"), page.get("error")
    metrics = page["metrics"]
    assert metrics["northHidden"]
    assert all(name in metrics["text"] for name in names)
    assert metrics["text"].count("Не измерено") == 3
    assert "Идея → проверенный результат" not in metrics["summary"]
    if width > 1100:
        assert_metric_columns(metrics, with_north_star=False)
    else:
        assert metrics["row"]["width"] == 0
        assert metrics["summaryVisible"]
        assert all(name in metrics["summary"] for name in names)


@pytest.mark.parametrize("width,height", [(1280, 720), (390, 844)])
def test_live_metrics_keep_north_star_layout(tmp_path, dashboard_data, width, height):
    data = dict(dashboard_data, standalone=True, live_metrics={
        "period": "Тестовый период", "north_star": {"label": "Основной показатель", "value": 12},
        "tiles": [{"label": f"Показатель {i}", "value": i} for i in range(3)]})
    page = render_dashboard(tmp_path, data, width, height)
    assert_overview_fits(page)
    if width > 1100:
        assert_metric_columns(page["metrics"], with_north_star=True)
    else:
        assert page["metrics"]["summaryVisible"]
        assert "Основной показатель" in page["metrics"]["summary"]


def test_future_and_published_releases_have_separate_details(page):
    assert not page.get("error"), page.get("error")
    future = page["dialogs"]["panel:release"]
    published = page["dialogs"]["published-release"]
    assert "1047" in future["text"] and future["detailsOpen"]
    assert "Итоговые проверки на коммите выпуска" in future["text"]
    assert "Доставка планируемой версии ещё не подтверждена" in future["text"]
    assert delivery_guide_link(future)
    assert REPO_URL + "/commit/" + "a" * 40 in future["links"]
    assert RELEASE_NOTE in published["text"] and RELEASE_NOTE not in future["text"]
    assert NEXT_NOTE in future["text"] and NEXT_NOTE not in published["text"]
    assert REPO_URL + "/blob/" + NEXT_SHA + "/" + NEXT_PATH in future["links"]
    assert {RELEASE_URL, REPO_URL + "/issues/1510", REPO_URL + "/pull/1434"} <= set(published["links"])
    for dialog in (future, published):
        assert dialog["closed"] and dialog["focusReturned"]


def delivery_guide_link(dialog):
    path = "/docs/agent-guides/release-replanning.md#частный-отчёт-о-доставке-в-дочерние-проекты"
    return any(unquote(url).endswith(path) for url in dialog["links"])


def test_private_report_is_available_after_release(tmp_path, dashboard_data):
    data = dict(dashboard_data, release_plan={"cycle_state": "idle", "target_version": None,
                                            "message": {"summary": "Новых изменений после выпуска пока нет."}})
    page = render_dashboard(tmp_path, data, 1280, 720)
    dialog = page["dialogs"]["panel:release"]
    assert delivery_guide_link(dialog)
    assert "Новых изменений после выпуска" in dialog["text"]
    assert "Доставка планируемой версии" not in dialog["text"]
    assert dialog["closed"] and dialog["focusReturned"]


def test_all_artifacts_open_their_own_content_and_restore_focus(page, dashboard_data):
    assert not page.get("error"), page.get("error")
    assert set(page["cards"]) == ARTIFACTS
    assert len(page["cards"]) == len(ARTIFACTS)
    for key in sorted(ARTIFACTS):
        actual = page["dialogs"][key]
        item = next(record for record in dashboard_data["spine"] if record["key"] == key)
        expected = dashboard_data["modals"].get(key, item)
        assert actual["title"] == expected["title"]
        assert any(url.endswith("/" + expected["path"]) for url in actual["links"]), key
        assert actual["closed"] and actual["focusReturned"], key
        assert actual["text"].strip() not in {"", "—"}, key
    passport = page["dialogs"]["passport"]
    assert any(url.endswith("/.ai/project/context/product/PRODUCT_PASSPORT.md") for url in passport["links"])
    assert "product-team" in passport["text"] and "продуктовые команды" in passport["text"].lower()
    assert "назвать должен человек" not in passport["text"]
    assert dashboard_data["north_star"] in page["dialogs"]["strategy"]["text"]
    for section in dashboard_data["passport_sections"]:
        assert (section.get("label") or section["name"]) in page["dialogs"]["passport"]["text"]


def test_release_notes_follow_vision_typography(page):
    vision = page["dialogs"]["vision"]["type"]
    assert vision["lead"] and vision["section"] and vision["detail"]
    for key in ("published-release", "panel:release"):
        release = page["dialogs"][key]["type"]
        assert release["paragraph"] == vision["lead"]
        assert release["item"] == vision["detail"]
        assert release["heading"] == vision["section"]
    source = page["dialogs"]["panel:release"]["type"]["source"]
    assert source["family"] == vision["section"]["family"]
    assert float(source["size"].removesuffix("px")) < float(vision["detail"]["size"].removesuffix("px"))

@pytest.mark.parametrize("width,height", [(305, 568), (320, 568), (844, 390)])
def test_overview_fits_when_github_is_unavailable(tmp_path, dashboard_data, width, height):
    data = dict(dashboard_data, issues=None, release_plan={"message": {
        "summary": "Не удалось подтвердить полный состав следующего выпуска."}})
    data["metrics"] = dict(data["metrics"], delivery_evidence={"tech": {
        "state": "unknown", "label": "результаты недоступны"}, "release": None})
    data["current_focus"] = dict(data["current_focus"], title="Завершить первую реальную задачу с Китом в каждом из трёх проектов")
    page = render_dashboard(tmp_path, data, width, height)
    assert not page["publishedReleaseAvailable"]
    assert_overview_fits(page)


def test_future_release_explains_deferred_work_and_unmapped_pr(tmp_path, dashboard_data):
    selection = {"milestone": {"name": "Проверка первого часа"},
                 "work": [{"title": "Подтвердить результат", "issue": 9, "scope": "in_milestone",
                           "goal_rank": 1, "reason": "deferred_for_version", "merged_prs": [10]},
                          {"title": "Сверить связь", "scope": "unknown", "goal_rank": None,
                           "reason": "completed_only", "merged_prs": []}],
                 "unmapped_prs": [{"pr": 1551, "closing_issues": [1483]}], "unmapped_deferred_issues": [90]}
    plan = dict(dashboard_data["release_plan"], selection=selection)
    page = render_dashboard(tmp_path, dict(dashboard_data, release_plan=plan), 1280, 720)
    dialog = page["dialogs"]["panel:release"]
    assert dialog["detailsOpen"] and "Проверка первого часа" in dialog["text"]
    assert "Задача отложена для этой версии. В составе уже есть PR #10." in dialog["text"]
    assert "PR #1551 (закрывает #1483)" in dialog["text"] and "#90" in dialog["text"]
    assert "Связь работы со слитым изменением для этой версии пока не подтверждена." in dialog["text"]


def test_chrome_cold_start_has_separate_deadline(tmp_path, monkeypatch):
    # Исполняемый двойник возвращает первый ответ. Монотонные часы моделируют
    # 20 секунд до открытия и следующие 16 секунд ожидания подключения к вкладке.
    chrome = tmp_path / "test-chrome"
    chrome.write_text(f"#!{sys.executable}\n" + """
import os
os.read(3, 65536)
os.write(4, b'{"id":1,"result":{"targetId":"blank"}}\\0')
os.read(3, 65536)
""", encoding="utf-8")
    chrome.chmod(0o700)
    times = iter([0, 20, 20, 20, 36])
    monkeypatch.setattr(sys.modules[__name__], "monotonic", lambda: next(times))
    with pytest.raises(TimeoutError, match="Target.attachToTarget за 15"):
        measure_in_chrome(str(chrome), tmp_path / "unused.html", 1101, 680)


def test_chrome_unrelated_event_does_not_reset_deadline(tmp_path, monkeypatch):
    chrome = tmp_path / "test-chrome"
    chrome.write_text(f"#!{sys.executable}\n" + """
import os
os.read(3, 65536)
os.write(4, b'{"method":"Target.targetCreated"}\\0')
""", encoding="utf-8")
    chrome.chmod(0o700)
    times = iter([0, 1, 59, 61])
    monkeypatch.setattr(sys.modules[__name__], "monotonic", lambda: next(times))
    with pytest.raises(TimeoutError, match="Target.createTarget за 60"):
        measure_in_chrome(str(chrome), tmp_path / "unused.html", 1101, 680)


def test_project_can_choose_theme_blocks_and_sections(tmp_path, dashboard_data):
    chrome = next((p for name in ("google-chrome", "chromium", "chromium-browser",
                                 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
                   if (p := shutil.which(name))), None)
    if not chrome:
        pytest.skip("Требуется Chrome")
    data = dict(dashboard_data, standalone=True, view={
        "theme": "mint", "blocks": ["metrics", "health"], "sections": [{"title": "Команда", "text": "Текст"}]},
        modals={"project-sections": {"title": "Разделы проекта", "sections": [{"h": "Команда", "body": "Текст"}]}})
    page = tmp_path / "custom.html"
    shutil.copyfile(ROOT / "dashboard/index.html", page)
    assert build_data.sync_snapshot(page, data) == 1
    probe = """(async () => {
      while(document.readyState!=="complete") await new Promise(r=>setTimeout(r,20));
      const button=document.querySelector("#project-sections-button");
      button.focus(); button.click();
      const title=document.querySelector("#modal-title").textContent;
      const text=document.querySelector("#modal-body").textContent;
      document.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape", bubbles:true}));
      return {theme:document.documentElement.dataset.theme,
        blocks:[...document.querySelectorAll("[data-block]")].filter(p=>p.offsetHeight).map(p=>p.dataset.block),
        title,text,focus:document.activeElement===button};
    })()"""
    assert measure_in_chrome(chrome, page, 1280, 720, probe) == {
        "theme": "mint", "blocks": ["metrics", "health"], "title": "Разделы проекта",
        "text": "КомандаТекст", "focus": True}


@pytest.fixture(scope="module", params=[320, 390, 1280])
def public_console_page(request, tmp_path_factory):
    """Execute the shipped reader/renderer; only the public API is a fixture."""
    width = request.param
    work = tmp_path_factory.mktemp('child-evidence-browser')
    chrome = next((p for name in ('google-chrome', 'chromium', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome') if (p := shutil.which(name))), None)
    if not chrome:
        if os.environ.get('GITHUB_ACTIONS') == 'true' and os.environ.get('RUNNER_OS') == 'Linux':
            pytest.fail('Chrome required for public console evidence')
        pytest.skip('Chrome required for public console evidence')
    page = work / 'console.html'
    build_data.render_child_page(work, page)
    data = build_data.build(work, standalone=True)
    data.update(product_name='Child', version='0.1.0-rc.13', channel='candidate', repo={'owner':'owner','name':'child','blob_base':'https://github.com/owner/child/blob/'+'a'*40})
    data['roadmap']=[{'key':key,'label':label,'items':['Подтверждённый пункт'],'total':1} for key,label in [('now','Сейчас'),('next','Дальше'),('later','Позже')]]
    data['github_sources'] = {'public_api':True,'checks':['dashboard-check.yml','quality.yml'],'deployment':{'workflow':'pages.yml','job':'publish'}}
    data['product_metric_definitions'] = [{'id':str(i),'name':name,'value':None,'state':'unmeasured','source':'metrics.md'} for i,name in enumerate(['Время сборки','Доля без ручных исправлений','Количество дашбордов'])]
    build_data.sync_snapshot(page, data)
    prelude = r'''<script>
    window.evidencePhase='pending';window.evidenceRequests=[];
    window.fetch=async function(url,options){
      evidenceRequests.push({url,options:{credentials:options.credentials,headers:options.headers}});
      if(evidencePhase==='offline'||(evidencePhase==='issues-offline'&&url.includes('/issues?')))return {ok:false,status:429};
      const sha='a'.repeat(40),base='https://api.github.com/repos/owner/child';
      const item=(id,path)=>({id,run_attempt:1,path:'.github/workflows/'+path,repository:{full_name:'owner/child'},head_branch:'main',head_sha:sha,event:'push',status:'completed',conclusion:'success',html_url:'https://github.com/owner/child/actions/runs/'+id});
      let body;
      if(url===base)body={private:false,full_name:'owner/child',default_branch:'main'};
      else if(url.includes('/git/ref/'))body={object:{sha}};
      else if(url.includes('/actions/runs?'))body={total_count:2,workflow_runs:[item(1,'dashboard-check.yml'),item(2,'quality.yml')]};
      else if(url.includes('/actions/workflows/')){const r=item(3,'pages.yml');r.event='workflow_dispatch';if(evidencePhase==='pending'){r.status='in_progress';r.conclusion=null;}body={total_count:1,workflow_runs:[r]};}
      else if(url.includes('/jobs')){const n=Number(url.match(/actions\/runs\/(\d+)/)[1]);body={total_count:1,jobs:[{name:n===3?'publish':'check',run_id:n,run_attempt:1,head_sha:sha,status:'completed',conclusion:'success'}]};}
      else if(url.includes('/issues?'))body=[];
      else throw Error('Unexpected API '+url);
      return {ok:true,status:200,json:async()=>body};
    };
    </script>'''
    page.write_text(page.read_text(encoding='utf-8').replace('<script>',prelude+'<script>',1),encoding='utf-8')
    original = page.read_bytes()
    probe = r'''(async()=>{
      while(document.readyState!=='complete')await new Promise(r=>setTimeout(r,20));
      const q=s=>document.querySelector(s),health=()=>q('#health-preview').textContent;
      const metricLayout=()=>({
        row:q('.metrics-row').getBoundingClientRect().toJSON(),north:q('#ns-metric').getBoundingClientRect().toJSON(),
        tiles:q('#metric-tiles').getBoundingClientRect().toJSON(),
        cards:[...q('#metric-tiles').children].map(el=>el.getBoundingClientRect().toJSON()),
        northHidden:q('#ns-metric').hidden});
      const until=async(test)=>{for(let i=0;i<150;i++){if(test())return;await new Promise(r=>setTimeout(r,20));}throw Error('Evidence did not update: '+health());};
      await until(()=>health().includes('2/2')&&health().includes('Публикация завершается')&&!q('#github-refresh').disabled);
      const before=evidenceRequests.length,initialLayout=metricLayout();
      evidencePhase='complete';q('#github-refresh').click();
      await until(()=>health().includes('Опубликовано: aaaaaaa')&&!q('#github-refresh').disabled);
      const confirmed={text:health(),links:[...q('#health-evidence').querySelectorAll('a')].map(a=>a.href),metrics:q('#overview').textContent,overflow:document.documentElement.scrollWidth>innerWidth+1};
      const after=evidenceRequests.length;
      const spineTarget=q('#spine [data-modal=metrics]');
      const target=spineTarget?.offsetParent!==null?spineTarget:q('#overview [data-modal=metrics]');
      const returnContainer=target.closest('[id]').id;
      const realFrame=window.requestAnimationFrame,realCancel=window.cancelAnimationFrame;
      let delayedFrame=null;
      window.requestAnimationFrame=callback=>{delayedFrame=callback;return 31337;};
      window.cancelAnimationFrame=id=>{if(id===31337)delayedFrame=null;else realCancel(id);};
      const key=target.getAttribute('data-modal');target.focus();target.click();
      await until(()=>!q('#backdrop').hidden);
      q('#github-refresh').click();await until(()=>!q('#github-refresh').disabled);
      document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
      if(delayedFrame)delayedFrame();
      window.requestAnimationFrame=realFrame;window.cancelAnimationFrame=realCancel;
      await until(()=>q('#backdrop').hidden);
      const focusReturned=document.activeElement.getAttribute('data-modal')===key&&document.activeElement.closest('[id]').id===returnContainer;
      const horizon=q('#road .rh.next');horizon.focus();horizon.click();
      await until(()=>!q('#backdrop').hidden);
      q('#github-refresh').click();await until(()=>!q('#github-refresh').disabled);
      document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
      await until(()=>q('#backdrop').hidden);
      const siblingFocus=document.activeElement.matches('#road .rh.next');
      evidencePhase='issues-offline';q('#github-refresh').click();
      await until(()=>q('#src-text').textContent.includes('не обновлён')&&!q('#github-refresh').disabled);
      const partial={health:health(),tasks:q('#tasks-count').textContent,footer:q('#src-text').textContent};
      evidencePhase='offline';q('#github-refresh').click();
      await until(()=>q('#src-text').textContent.includes('не обновлён')&&!q('#github-refresh').disabled);
      return {confirmed,partial,before,after,initialLayout,refreshedLayout:metricLayout(),focusReturned,siblingFocus,fallback:health(),fallbackOverflow:document.documentElement.scrollWidth>innerWidth+1,footer:q('#src-text').textContent,requests:evidenceRequests};
    })()'''
    result = measure_in_chrome(chrome,page,width,1000,probe)
    result['file_unchanged'] = page.read_bytes() == original
    return result


def test_child_console_reads_main_and_confirmed_pages(public_console_page):
    result = public_console_page['confirmed']
    assert 'Проверки aaaaaaa · 2/2' in result['text']
    assert 'Опубликовано: aaaaaaa' in result['text']
    assert 'Не оценена' in result['text']
    assert 'TTVO' not in result['text']
    assert 'https://github.com/owner/child/actions/runs/3' in result['links']
    assert not result['overflow']


def test_child_console_api_failure_preserves_confirmed_evidence(public_console_page):
    assert 'Опубликовано: aaaaaaa' in public_console_page['fallback']
    assert '2/2' in public_console_page['fallback']
    assert 'не обновлён' in public_console_page['footer']
    assert not public_console_page['fallbackOverflow']


def test_child_console_refresh_is_read_only_without_second_deploy(public_console_page):
    assert public_console_page['after'] > public_console_page['before']
    assert public_console_page['file_unchanged']
    assert all('/dispatches' not in item['url'] and item['options']['credentials']=='omit' and 'Authorization' not in item['options']['headers'] for item in public_console_page['requests'])


def test_child_console_known_metric_names_are_not_invented_measurements(public_console_page):
    text = public_console_page['confirmed']['metrics']
    for name in ('Время сборки','Доля без ручных исправлений','Количество дашбордов'):
        assert name in text
    assert 'Не измерено' in text
    assert 'Идея → проверенный результат' not in text


def test_child_console_refresh_preserves_full_width_metrics(public_console_page):
    for key in ("initialLayout", "refreshedLayout"):
        metrics = public_console_page[key]
        if metrics["row"]["width"]:
            assert_metric_columns(metrics, with_north_star=False)
        else:
            assert metrics["northHidden"]


def test_child_console_stale_issue_list_is_not_labeled_fresh(public_console_page):
    partial = public_console_page["partial"]
    assert "список из снимка" in partial["tasks"]
    assert "не обновлён" in partial["footer"]
    assert "Опубликовано: aaaaaaa" in partial["health"]


def test_child_console_background_refresh_keeps_dialog_return_focus(public_console_page):
    assert public_console_page["focusReturned"]


def test_child_console_refresh_returns_to_same_horizon_not_first_sibling(public_console_page):
    assert public_console_page["siblingFocus"]


@pytest.mark.parametrize("known", [True, False], ids=["long-lists", "missing-plan"])
def test_team_overview_keeps_decisions_and_work_accessible(tmp_path, dashboard_data, known):
    rows = [{"title": f"Зависимость {n}", "detail": "Согласовать источник"} for n in range(40)]
    data = dict(dashboard_data, standalone=True, current_focus=None,
                work_now=[dict(rows[-1], status="blocked", blocked_by="Ожидаем договор")] if known else None,
                decisions={"team": rows, "owner": []} if known else None)
    page = render_dashboard(tmp_path, data, 1280, 720)
    assert_overview_fits(page)
    for key, expected in (("panel:work", "Ожидаем договор"), ("panel:decisions", "Зависимость 39")):
        dialog = page["dialogs"][key]
        assert (expected if known else "Нет данных плана") in dialog["text"]
        assert dialog["closed"] and dialog["focusReturned"]


@pytest.mark.parametrize("width,height", [(1280, 720), (1440, 900), (390, 844)])
def test_product_overview_widgets(tmp_path, dashboard_data, width, height):
    chrome = next((p for name in ("google-chrome", "chromium", "chromium-browser",
                                 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
                   if (p := shutil.which(name))), None)
    if not chrome:
        pytest.skip("Требуется Chrome")
    data = dict(dashboard_data, standalone=True, live_metrics={
        "north_star": {"label": "Используют", "value": 3, "previous": 1}, "period": "Неделя"})
    data["repo"] = {"owner": "org", "name": "test", "blob_base": "https://github.com/org/test/blob/" + "a"*40}
    data["github_sources"] = {"public_api": True}
    data["metrics"] = dict(data["metrics"], delivery_evidence={
        "tech": {"head": "b"*40, "state": "green", "label": "Успешно"}})
    build_data.attach_overview(ROOT, data)
    page = tmp_path / "console.html"
    shutil.copyfile(ROOT / "dashboard/index.html", page)
    assert build_data.sync_snapshot(page, data) == 1
    page.write_text(page.read_text(encoding="utf-8").replace(
        "<script>", "<script>window.fetch=async()=>{throw Error('offline')}</script><script>", 1), encoding="utf-8")
    probe = """(async()=>{
      while(document.readyState!=="complete")await new Promise(r=>setTimeout(r,20));
      const q=s=>document.querySelector(s), widgets=[...document.querySelectorAll("[data-block]")];
      const results=[];
      for(const w of widgets){
        w.click();
        results.push(!q("#backdrop").hidden&&q("#modal-body").textContent.trim().length>0);
        document.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
      }
      return {count:results.filter(Boolean).length,artifacts:q("#spine").children.length,
        live:q(".measure").textContent.includes("Используют3"),
        mismatch:q(".quality .engineRow.caution:nth-of-type(2)")?.textContent.includes("Другая версия"),
        fits:document.documentElement.scrollWidth<=innerWidth&&(innerWidth<1000||document.documentElement.scrollHeight<=innerHeight)};
    })()"""
    assert measure_in_chrome(chrome, page, width, height, probe) == {
        "count": 10, "artifacts": 8, "live": True, "fits": True, "mismatch": True}


@pytest.mark.parametrize("width", [360, 1280])
def test_search_can_widen_scope_without_losing_query(tmp_path, dashboard_data, width):
    chrome = next((p for name in ("google-chrome", "chromium", "chromium-browser",
                                 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
                   if (p := shutil.which(name))), None)
    if not chrome:
        pytest.skip("Требуется Chrome")
    data = dict(dashboard_data)
    build_data.attach_overview(ROOT, data)
    rows = [["Первая", "Тесты", "", ""], ["Вторая", "Ревью отчёта", "", ""]]
    data["brief"].update(catalog=rows, route=rows)
    page = tmp_path / "search.local.html"
    shutil.copyfile(ROOT / "dashboard/index.html", page)
    assert build_data.sync_snapshot(page, data) == 1
    probe = """(async()=>{
      while(document.readyState!=="complete")await new Promise(requestAnimationFrame);
      const q=s=>document.querySelector(s), result=[];
      for(const panel of ["abilities","plan"]){
        const trigger=q('[data-modal="panel:'+panel+'"]');
        trigger.focus();trigger.click();
        await new Promise(requestAnimationFrame);
        const input=q(".findList"), group=q(".chooseGroup");
        const search=text=>{input.value=text;input.dispatchEvent(new Event("input"))};
        group.value="Первая";
        search("отчет РЕВЬЮ");
        const action=q(".widenSearch");
        const filtered=group.value==="Первая"&&!q(".matchRow");
        const count=q("#other-matches")?.textContent;
        if(action){action.focus();action.click()}
        const found=q(".matchRow strong")?.textContent;
        const preserved=input.value==="отчет РЕВЬЮ"&&!group.value&&document.activeElement===input;
        group.value="Первая";search("неизвестно");
        const empty=!q(".widenSearch")&&!q(".matchRow");
        q(".clearList").click();
        const reset=!input.value&&!group.value&&document.querySelectorAll(".matchRow").length===2;
        document.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
        result.push({filtered,count,found,preserved,empty,reset,returned:document.activeElement===trigger});
      }
      return result;
    })()"""
    abilities, plan = measure_in_chrome(chrome, page, width, 800, probe)
    expected = dict(filtered=True, found="Ревью отчёта", preserved=True, empty=True, reset=True, returned=True)
    assert abilities == dict(expected, count="В других группах найдено: 1")
    assert plan == dict(expected, count="В других разделах найдено: 1")
