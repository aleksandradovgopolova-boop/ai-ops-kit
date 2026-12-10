import hashlib
import json
import re

import pytest

from dashboard import build_data


def snapshot(page):
    return json.loads(re.search(r"const SNAPSHOT = (.*?);\n  /\* SNAPSHOT:END", page.read_text(encoding="utf-8"), re.S)[1])


def test_standalone_uses_child_sources(tmp_path):
    (tmp_path / "README.md").write_text("# Ирис\n", encoding="utf-8")
    metrics = tmp_path / ".ai/project/context/product/ProductMetrics.md"
    metrics.parent.mkdir(parents=True)
    metrics.write_text("---\nstatus: draft\n---\n# Метрики\n## Цель\nВремя подготовки\n", encoding="utf-8")
    assert build_data.child_console(tmp_path, None) == 0
    data = snapshot(tmp_path / "product-console.html")
    assert data["product_name"] == "Ирис"
    assert data["metrics"]["observations"] is None
    assert data["modals"]["metrics"]["sections"][0]["body"] == "Время подготовки"
    assert len(data["spine"]) == 8


def test_migration_preserves_previous_bytes_and_refuses_edited_page(tmp_path):
    page = tmp_path / "product-console.html"
    original = b"previous console"
    page.write_bytes(original)
    with pytest.raises(ValueError):
        build_data.child_console(tmp_path, None)
    digest = hashlib.sha256(original).hexdigest()
    assert build_data.child_console(tmp_path, digest) == 0
    assert (tmp_path / f".product-console-{digest}.bak").read_bytes() == original
    assert build_data.child_console(tmp_path, None) == 0
    page.write_text(page.read_text(encoding="utf-8").replace("<title>", "<title>changed"), encoding="utf-8")
    changed = page.read_bytes()
    with pytest.raises(ValueError):
        build_data.child_console(tmp_path, None)
    assert page.read_bytes() == changed


def test_external_document_is_rejected_before_writing(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "private.md"
    outside.write_text("# private", encoding="utf-8")
    (root / "README.md").symlink_to(outside)
    with pytest.raises(ValueError, match="пределы проекта"):
        build_data.child_console(root, None)
    assert not (root / "product-console.html").exists()


@pytest.mark.parametrize("evidence", ["[one]", "observations: [one]", "observations: [{metrics: [one]}]"])
def test_invalid_optional_observations_still_open_console(tmp_path, evidence):
    source = tmp_path / "context/product/metric-observations.yaml"
    source.parent.mkdir(parents=True)
    source.write_text(evidence, encoding="utf-8")
    decisions = tmp_path / "decisions/registry.yaml"
    decisions.parent.mkdir()
    decisions.write_text("[one]", encoding="utf-8")
    assert build_data.child_console(tmp_path, None) == 0
    data = snapshot(tmp_path / "product-console.html")
    assert data["north_star"] is None
    assert data["metrics"]["observations"] is None


def test_owner_offer_decline_and_later_accept(tmp_path):
    from ai_ops_kit.planning.first_hour import console_offer

    assert console_offer(tmp_path)
    assert not (tmp_path / "product-console.html").exists()
    assert build_data.answer_offer(tmp_path, "no") == 0
    assert console_offer(tmp_path) is None
    assert not (tmp_path / "product-console.html").exists()
    assert build_data.answer_offer(tmp_path, "yes") == 0
    assert (tmp_path / "product-console.html").is_file()
    assert console_offer(tmp_path) is None
    assert not (tmp_path / ".github").exists()


def test_existing_console_never_replaced_by_answer(tmp_path):
    from ai_ops_kit.planning.first_hour import console_offer

    page = tmp_path / "dashboard/index.html"
    page.parent.mkdir()
    page.write_text("existing", encoding="utf-8")
    assert console_offer(tmp_path) is None
    assert build_data.answer_offer(tmp_path, "yes") == 0
    assert page.read_text(encoding="utf-8") == "existing"
    assert not (tmp_path / "product-console.html").exists()


def test_pages_contains_only_fresh_snapshot(tmp_path):
    (tmp_path / "README.md").write_text("# До", encoding="utf-8")
    build_data.answer_offer(tmp_path, "yes")
    (tmp_path / "README.md").write_text("# После", encoding="utf-8")
    (tmp_path / ".env").write_text("test-private-marker", encoding="utf-8")
    dest = tmp_path / "site"
    assert build_data.pages_artifact(tmp_path, dest) == 0
    assert [p.name for p in dest.iterdir()] == ["index.html"]
    assert snapshot(dest / "index.html")["product_name"] == "После"
    assert "test-private-marker" not in (dest / "index.html").read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        build_data.pages_artifact(tmp_path, dest)


def test_pages_workflow_refuses_existing_publisher(tmp_path):
    root = tmp_path / ".github/workflows"
    root.mkdir(parents=True)
    publisher = root / "existing.yaml"
    publisher.write_text("uses: actions/deploy-pages@v5", encoding="utf-8")
    with pytest.raises(ValueError, match="уже есть издатель"):
        build_data.enable_pages(tmp_path)
    assert list(root.iterdir()) == [publisher]


def test_dedicated_pages_is_opt_in_and_repeatable(tmp_path):
    import yaml

    assert build_data.enable_pages(tmp_path) == build_data.enable_pages(tmp_path) == 0
    doc = yaml.safe_load((tmp_path / ".github/workflows/ai-ops-product-console-pages.yml").read_text(encoding="utf-8"))
    build = doc["jobs"]["build"]
    assert "AI_OPS_CONSOLE_PAGES == 'dedicated'" in build["if"]
    assert "default_branch" in build["if"]
    assert build["permissions"] == {"contents": "read"}
    assert build["name"] == "ai-ops-console-build"
    assert doc["jobs"]["deploy"]["name"] == "ai-ops-console-publish"
    assert doc["jobs"]["deploy"]["needs"] == "build"
    assert set(doc.get("on", doc.get(True))) == {"push", "schedule", "workflow_dispatch"}


def test_pages_refuses_user_owned_page(tmp_path):
    page = tmp_path / "product-console.html"
    page.write_text("custom site", encoding="utf-8")
    output = tmp_path / "site"
    with pytest.raises(ValueError, match="миграцию"):
        build_data.pages_artifact(tmp_path, output)
    assert page.read_text(encoding="utf-8") == "custom site"
    assert not output.exists()


def test_project_view_survives_rebuild_and_pages(tmp_path):
    from ai_ops_kit.planning.first_hour import CONSOLE_DECISION
    config = (tmp_path / CONSOLE_DECISION).with_name("view.json")
    config.parent.mkdir(parents=True)
    view = {"blocks": ["metrics", "health"], "theme": "mint",
            "sections": [{"title": "Команда", "text": "Локальное описание"}]}
    config.write_text(json.dumps(view), encoding="utf-8")
    original = config.read_bytes()
    build_data.child_console(tmp_path, None)
    dest = tmp_path / "site"
    build_data.pages_artifact(tmp_path, dest)
    for page in (tmp_path / "product-console.html", dest / "index.html"):
        data = snapshot(page)
        assert data["view"] == view
        assert data["modals"]["project-sections"]["sections"][0]["body"] == "Локальное описание"
    assert config.read_bytes() == original


def test_invalid_project_view_keeps_previous_console(tmp_path):
    build_data.answer_offer(tmp_path, "yes")
    page = tmp_path / "product-console.html"
    before = page.read_bytes()
    assert "view" not in snapshot(page)
    (tmp_path / ".ai/project/product-console/view.json").write_text('{"blocks":["health","health"]}', encoding="utf-8")
    with pytest.raises(ValueError, match="view.json"):
        build_data.child_console(tmp_path, None)
    assert page.read_bytes() == before


def test_child_metric_document_and_dated_observations_share_modal(tmp_path):
    doc = tmp_path / ".ai/project/context/product/ProductMetrics.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("# Метрики\n## Цель\nВремя подготовки\n", encoding="utf-8")
    obs = tmp_path / "context/product/metric-observations.yaml"
    obs.parent.mkdir(parents=True)
    obs.write_text("aggregate: {n: 1}\nobservations: [{date: 2026-12-02}]\n", encoding="utf-8")
    assert build_data.child_console(tmp_path, None) == 0
    data = snapshot(tmp_path / "product-console.html")
    modal = data["modals"]["metrics"]
    assert modal["sections"][0]["body"] == "Время подготовки"
    assert any("n=1" in section["h"] for section in modal["sections"])
    assert not modal["note"]
    assert data["metrics"]["observations"]["observations"][0]["date"] == "2026-12-02"


def test_child_and_pages_use_local_fonts_without_altering_parent_template(tmp_path):
    from html.parser import HTMLParser
    from pathlib import Path

    class FontResources(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag == "link":
                href = dict(attrs).get("href", "")
                assert "fonts.googleapis.com" not in href and "fonts.gstatic.com" not in href

    template = Path(build_data.__file__).with_name("index.html")
    original = template.read_bytes()
    assert b'rel="stylesheet" href="https://fonts.googleapis.com/' in original
    assert build_data.child_console(tmp_path, None) == 0
    assert build_data.pages_artifact(tmp_path, tmp_path / "site") == 0
    for page in (tmp_path / "product-console.html", tmp_path / "site/index.html"):
        FontResources().feed(page.read_text(encoding="utf-8"))
    assert template.read_bytes() == original


@pytest.mark.parametrize("prior", [None, b"previous snapshot"])
@pytest.mark.parametrize("valid", [False, True])
def test_optional_shared_pages_refresh(tmp_path, prior, valid):
    import subprocess
    from pathlib import Path

    import yaml

    kit = Path(build_data.__file__).resolve().parents[1]
    guide = (kit / "commands/task/ai-run.md").read_text(encoding="utf-8")
    snippet = re.search(r"```yaml\n(- name: Обновить снимок пульта\n.*?)\n```", guide, re.S)
    step, = yaml.safe_load(snippet[1])
    assert step["continue-on-error"] is True
    managed = tmp_path / ".ai/managed"
    managed.mkdir(parents=True)
    (managed / "dashboard").symlink_to(kit / "dashboard", target_is_directory=True)
    if valid:
        build_data.child_console(tmp_path, None)
    dest = tmp_path / "_site"
    dest.mkdir()
    console = dest / "product-console.html"
    if prior is not None:
        console.write_bytes(prior)
    product = dest / "index.html"
    product.write_bytes(b"product release")
    result = subprocess.run([step["shell"], "-c", step["run"]], cwd=tmp_path, capture_output=True)
    assert (b"::warning::" in result.stdout) == (not valid)
    assert (result.returncode == 0) == valid
    if valid:
        assert len(snapshot(console)["spine"]) == 8
    elif prior is None:
        assert not console.exists()
    else:
        assert console.read_bytes() == prior
    assert not list(tmp_path.glob("console-stage.*"))
    assert product.read_bytes() == b"product release"


@pytest.mark.parametrize("fixture", ["console-pages-4.18.3.txt", "console-pages-before-evidence.txt"])
def test_upgrade_dedicated_publisher_preserves_owner_edits(tmp_path, fixture):
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    previous = (root / "tests/fixtures" / fixture).read_bytes()
    publisher = tmp_path / ".github/workflows/ai-ops-product-console-pages.yml"
    publisher.parent.mkdir(parents=True)
    customized = previous + b"# project settings\n"
    publisher.write_bytes(customized)
    with pytest.raises(ValueError, match="изменён владельцем"):
        build_data.enable_pages(tmp_path)
    assert publisher.read_bytes() == customized

    publisher.write_bytes(previous)
    assert build_data.enable_pages(tmp_path) == build_data.enable_pages(tmp_path) == 0
    assert publisher.read_bytes() == (root / "templates/ci/product-console-pages.yml").read_bytes()


def test_console_keeps_product_intro_and_roadmap_goal(tmp_path):
    readme = "# Свет\n\n**Русский · [English](README.en.md)**\n\n**Свет для\nкоманды.**\nОписание сервиса. Остальные детали.\n"
    title = "Команда видит, какие работы готовы к выпуску"
    road = f"# Карта\n\n## Сейчас\n- `visible-work` — {title}. Пояснение.\n"
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    (tmp_path / "ROADMAP.md").write_text(road, encoding="utf-8")
    assert build_data.child_console(tmp_path, None) == 0
    data = snapshot(tmp_path / "product-console.html")
    assert data["product_tagline"] == {"tagline": "Свет для команды.", "subtitle": "Описание сервиса."}
    assert data["roadmap"][0]["items"] == [title]
    plan = {"goals": [{"id": "visible-work", "status": "active"}]}
    assert build_data.goals(plan, road)["titles"]["visible-work"] == title
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == readme
    assert (tmp_path / "ROADMAP.md").read_text(encoding="utf-8") == road


@pytest.mark.parametrize("body", ["Обычное введение.\n\n**Позднее выделение**",
                                  "## Настройка\n\n**Шлюз моделей**",
                                  "**Описание.**\n\n## Настройка\n\nСлужебный текст",
                                  "**Описание.**\n\nНастройка\n---------\nЗапустите make.",
                                  "**Описание.**\n\n| ОС | Команда |\n|---|---|",
                                  "**Описание.**\n\n***\n\nТехнические данные",
                                  "**Описание.**\n***\n\n## Установка",
                                  "**Описание.**\n_ _ _\nТехнические данные"])
def test_console_intro_stops_at_document_boundaries(tmp_path, body):
    (tmp_path / "README.md").write_text(f"# Свет\n\n{body}\n", encoding="utf-8")
    expected = {"tagline": "Описание.", "subtitle": None} if body.startswith("**Описание") else None
    assert build_data.product_tagline(tmp_path) == expected


def test_unpunctuated_roadmap_goal_ends_before_next_paragraph():
    title = "Разработчик видит, какие проверки обязательны для проекта"
    assert build_data._road_bullets(f"- {title}\n\nСлужебное пояснение.\n")["items"] == [title]


def test_empty_console_reports_missing_artifact_sources_without_blocking(tmp_path, capsys):
    assert build_data.child_console(tmp_path, None) == 0
    page = tmp_path / "product-console.html"
    message = "Источники артефактов не найдены (0 из 8)"
    output = capsys.readouterr()
    assert output.out.strip() == str(page)
    assert message in output.err
    assert snapshot(page)["artifact_source_status"] == message


def test_pages_recounts_artifact_sources_from_current_child(tmp_path, capsys):
    assert build_data.child_console(tmp_path, None) == 0
    original = tmp_path / "product-console.html"
    old_bytes = original.read_bytes()
    capsys.readouterr()
    doc = tmp_path / ".ai/project/context/product/ProductVision.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("---\nstatus: draft\n---\n## Цель\nОписание", encoding="utf-8")
    dest = tmp_path / "site"
    assert build_data.pages_artifact(tmp_path, dest) == 0
    output = capsys.readouterr()
    message = "Источники артефактов: 1 из 8"
    assert output.out.strip() == str(dest / "index.html")
    assert message in output.err
    data = snapshot(dest / "index.html")
    assert data["artifact_source_status"] == message
    assert next(item for item in data["spine"] if item["key"] == "vision")["state"] == "draft"
    assert original.read_bytes() == old_bytes


@pytest.mark.parametrize(("source", "content", "key", "expected"), [
    ("docs/CAPABILITY_MAP.md", "# Возможности\nПоиск по документам", "capability", "documented"),
    (".ai/project/context/product/ProductVision.md", "", "vision", "template"),
    (".research", "обычный файл", "discovery", "missing"),
])
def test_source_status_uses_resolved_artifact_type(tmp_path, source, content, key, expected):
    path = tmp_path / source
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    data = build_data.build(tmp_path, standalone=True)
    item = next(x for x in data["spine"] if x["key"] == key)
    assert item["state"] == expected
    assert item["path"] == (None if expected == "missing" else source)
    assert data["artifact_source_status"] == ("Источники артефактов не найдены (0 из 8)"
                                             if expected == "missing" else "Источники артефактов: 1 из 8")
