import copy
import hashlib
import json
import re
import subprocess
from pathlib import Path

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


def test_child_metrics_document_supplies_north_star_without_kit_decision(tmp_path):
    metrics = tmp_path / ".ai/project/context/product/ProductMetrics.md"
    metrics.parent.mkdir(parents=True)
    metrics.write_text(
        "# Метрики\n\n## North star\n\n**Доля заказов в срок.**\nБез измерения.\n\n## Outcome metrics\n\n- **Срок** — пока не измерен.\n",
        encoding="utf-8")
    data = build_data.build(tmp_path, standalone=True)
    assert data["north_star"] == "Доля заказов в срок."
    assert data["metrics"]["north_star_defined"] is True
    assert data["metrics"]["outcomes_filled"] is True
    assert data["modals"]["metrics"]["path"] == ".ai/project/context/product/ProductMetrics.md"
    assert data["modals"]["metrics"]["lead"] == "Доля заказов в срок."
    bodies = " ".join(section.get("body", "") for section in data["modals"]["metrics"]["sections"])
    assert "Доля заказов в срок." in bodies and "**" not in bodies


def test_child_north_star_when_metrics_section_is_last(tmp_path):
    metrics = tmp_path / ".ai/project/context/product/ProductMetrics.md"
    metrics.parent.mkdir(parents=True)
    metrics.write_text(
        "# Метрики\n\n## Outcome metrics\n\n- **Срок** — пока не измерен.\n\n## North star\n\n**Доля заказов в срок.**\nБез измерения.\n",
        encoding="utf-8")
    assert build_data.child_console(tmp_path, None) == 0
    data = snapshot(tmp_path / "product-console.html")
    assert data["north_star"] == "Доля заказов в срок."
    assert data["modals"]["metrics"]["lead"] == "Доля заказов в срок."
    assert data["metrics"]["outcomes_filled"] is True
    assert data["metrics"]["observations"] is None


def test_configured_console_path_is_used_and_missing_path_is_not_replaced(tmp_path):
    (tmp_path / ".ai-ops.yaml").write_text(
        "product_console:\n  metrics: docs/metrics.md\n  vision: docs/vision.md\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/metrics.md").write_text(
        "# Метрики\n\n## North star\n\n**Свой показатель.**\n\n## Дальше\n", encoding="utf-8")
    fallback = tmp_path / ".ai/project/context/product/ProductMetrics.md"
    fallback.parent.mkdir(parents=True)
    fallback.write_text("# Метрики\n\n## North star\n\n**Чужой показатель.**\n\n## Дальше\n", encoding="utf-8")
    data = build_data.build(tmp_path, standalone=True)
    metrics = next(item for item in data["spine"] if item["key"] == "metrics")
    vision = next(item for item in data["spine"] if item["key"] == "vision")
    assert metrics["path"] == "docs/metrics.md"
    assert data["north_star"] == "Свой показатель."
    assert vision["state"] == "missing" and vision["path"] is None


def test_console_path_outside_project_does_not_replace_previous_page(tmp_path):
    page = tmp_path / "product-console.html"
    assert build_data.child_console(tmp_path, None) == 0
    before = page.read_bytes()
    (tmp_path / ".ai-ops.yaml").write_text("product_console:\n  metrics: ../outside.md\n", encoding="utf-8")
    with pytest.raises(ValueError, match="внутри проекта"):
        build_data.child_console(tmp_path, None)
    assert page.read_bytes() == before


def test_kit_console_keeps_its_north_star_without_child_paths():
    root = Path(__file__).resolve().parents[2]
    data = build_data.build(root)
    assert data["north_star"] == build_data.north_star(root)
    assert data["north_star"]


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
    assert step["timeout-minutes"] == 1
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


# Declared sources, exact GitHub evidence and Python/browser parity.
SHA = 'a' * 40
OTHER = 'b' * 40
PROFILE = {'github': {'public_api': True, 'checks': ['dashboard-check.yml', 'quality.yml'], 'deployment': {'workflow': 'pages.yml', 'job': 'publish'}}}


def run(number, path, **overrides):
    return {'id': number, 'run_attempt': 1, 'path': '.github/workflows/' + path,
            'repository': {'full_name': 'owner/child'}, 'head_branch': 'main', 'head_sha': SHA,
            'event': 'push', 'status': 'completed', 'conclusion': 'success',
            'html_url': f'https://github.com/owner/child/actions/runs/{number}', **overrides}


@pytest.fixture
def api_data():
    return {'checks': [run(1, 'dashboard-check.yml'), run(2, 'quality.yml')],
            'publications': [run(3, 'pages.yml', event='workflow_dispatch')],
            'jobs': [{'name': 'publish', 'run_id': 3, 'run_attempt': 1, 'head_sha': SHA, 'status': 'completed', 'conclusion': 'success'}],
            'quality_jobs': {i:[{'name':'check','run_id':i,'run_attempt':1,'head_sha':SHA,'status':'completed','conclusion':'success'}] for i in (1,2)},
            'issues': [{'number': 10, 'title': 'Known task', 'updated_at': '2026-12-10T10:00:00Z'},
                       {'number': 11, 'title': 'Pull request', 'updated_at': '2026-12-10T10:00:00Z', 'pull_request': {}}]}


def reader(data):
    def api(path, collection=None):
        assert path.startswith('repos/owner/child')
        if path == 'repos/owner/child':
            return {'private': False, 'full_name': 'owner/child', 'default_branch': 'main'}
        if '/git/ref/' in path:
            return {'object': {'sha': SHA}}
        if '/actions/runs?' in path:
            return data['checks']
        if '/actions/workflows/' in path:
            assert 'pages.yml' in path
            return data['publications']
        if '/jobs' in path:
            assert '/attempts/1/' in path
            number = int(path.split('/actions/runs/')[1].split('/')[0])
            return data['quality_jobs'][number] if number in data['quality_jobs'] else data['jobs']
        if '/issues?' in path:
            return data['issues']
        raise AssertionError(path)
    return api


def evidence(data):
    return build_data.source_evidence({'owner': 'owner', 'name': 'child'}, PROFILE, reader(data))


def test_exact_main_checks_and_pages_job_are_confirmed_without_github_release(api_data):
    result = evidence(api_data)
    assert result['tech']['state'] == 'green'
    assert (result['tech']['head'], result['tech']['passed'], result['tech']['total']) == (SHA, 2, 2)
    assert result['deploy']['state'] == 'green'
    assert result['deploy']['sha'] == SHA
    assert result['deploy']['url'].endswith('/actions/runs/3')
    assert result['release'] is None


@pytest.mark.parametrize('change', ['missing', 'old_sha', 'other_repo', 'wrong_branch', 'cancelled', 'skipped', 'pending', 'failure'])
def test_non_success_or_wrong_revision_is_never_green(api_data, change):
    first = api_data['checks'][0]
    if change == 'missing':
        api_data['checks'].pop(0)
    elif change == 'old_sha':
        first['head_sha'] = OTHER
    elif change == 'other_repo':
        first['repository'] = {'full_name': 'other/repo'}
    elif change == 'wrong_branch':
        first['head_branch'] = 'feature'
    elif change == 'pending':
        first.update(status='in_progress', conclusion=None)
    else:
        first['conclusion'] = change
    assert evidence(api_data)['tech']['state'] != 'green'


def test_later_failed_attempt_overrides_previous_success(api_data):
    api_data['checks'].append(run(1, 'dashboard-check.yml', run_attempt=2, conclusion='failure'))
    assert evidence(api_data)['tech']['state'] == 'red'


@pytest.mark.parametrize('change', ['missing', 'skipped', 'old_sha', 'old_attempt', 'duplicate'])
def test_pages_run_success_without_exact_successful_publish_job_is_not_green(api_data, change):
    job = api_data['jobs'][0]
    if change == 'missing':
        api_data['jobs'].clear()
    elif change == 'duplicate':
        api_data['jobs'] *= 2
    elif change == 'old_sha':
        job['head_sha'] = OTHER
    elif change == 'old_attempt':
        job['run_attempt'] = 2
    else:
        job['conclusion'] = change
    assert evidence(api_data)['deploy']['state'] != 'green'


def test_predeploy_pending_then_completed_is_observed_without_second_publication(api_data):
    api_data['publications'][0].update(status='in_progress', conclusion=None)
    before = copy.deepcopy(api_data)
    assert evidence(api_data)['deploy']['pending']
    assert api_data == before, 'The reader must not perform or mutate a publication'
    api_data['publications'][0].update(status='completed', conclusion='success')
    assert evidence(api_data)['deploy']['state'] == 'green'
    assert len(api_data['publications']) == 1, 'Same run, no second deploy'


def test_open_child_issues_are_read_and_pull_requests_excluded(api_data):
    assert [i['id'] for i in evidence(api_data)['issues']] == [10]


def test_api_unavailable_is_an_explicit_source_error():
    def denied(*_):
        raise OSError('HTTP 403')
    result = build_data.source_evidence({'owner': 'owner', 'name': 'child'}, PROFILE, denied)
    assert result['tech']['state'] == result['deploy']['state'] == 'unknown'
    assert '403' in result['tech']['detail']


def test_private_repository_is_not_read_with_public_browser_adapter():
    calls = []
    def private(path, collection=None):
        calls.append(path)
        return {'private': True, 'full_name': 'owner/child'}
    result = build_data.source_evidence({'owner': 'owner', 'name': 'child'}, PROFILE, private)
    assert result['tech']['state'] == 'unknown'
    assert calls == ['repos/owner/child']


def write_profile(root, profile):
    (root / '.ai/project/product-console').mkdir(parents=True, exist_ok=True)
    (root / '.github/workflows').mkdir(parents=True, exist_ok=True)
    (root / '.github/workflows/pages.yml').write_text('name: Pages\n')
    (root / '.ai/project/product-console/sources.json').write_text(json.dumps(profile))


def test_version_and_known_metric_names_are_read_from_declared_sources(tmp_path):
    profile = {**PROFILE, 'version': {'path': 'kit-release.json', 'key': 'version', 'channel_key': 'channel'},
               'metrics': {'path': 'metrics.md', 'id_column': 'ID', 'name_column': 'Метрика'}}
    write_profile(tmp_path, profile)
    (tmp_path / 'kit-release.json').write_text('{"version":"0.1.0-rc.13","channel":"candidate"}')
    (tmp_path / 'metrics.md').write_text('| ID | Метрика |\n|---|---|\n| time | Время сборки |\n| count | Количество дашбордов |\n')
    result = build_data.child_sources(tmp_path)
    assert result['version_value'] == '0.1.0-rc.13'
    assert result['channel_value'] == 'candidate'
    assert [m['name'] for m in result['metric_definitions']] == ['Время сборки', 'Количество дашбордов']
    assert all(m['value'] is None and m['state'] == 'unmeasured' for m in result['metric_definitions'])


def test_source_symlink_outside_project_is_rejected(tmp_path):
    root = tmp_path / 'child'
    root.mkdir()
    outside = tmp_path / 'external.json'
    outside.write_text('{"version":"private"}')
    (root / 'version.json').symlink_to(outside)
    write_profile(root, {'version': {'path': 'version.json', 'key': 'version'}})
    with pytest.raises(ValueError, match='пределы'):
        build_data.child_sources(root)


def test_invalid_profile_does_not_silently_generate_empty_fields(tmp_path):
    write_profile(tmp_path, {'github': {'public_api': True, 'deployment': {'workflow': 'pages.yml', 'job': 'publish'}, 'checks': []}})
    with pytest.raises(ValueError):
        build_data.child_sources(tmp_path)


def test_catalog_is_inventory_not_invented_production(tmp_path):
    profile = {'catalog': {'path':'manifest.json','items_key':'parts','name_key':'title','description_key':'purpose','status_key':'status','group_key':'group','title':'Каталог кита'}}
    write_profile(tmp_path, profile)
    (tmp_path/'manifest.json').write_text(json.dumps({'parts':[{'title':'Таблица','purpose':'Строки и сортировка','status':'стабильный','group':'Данные'}]}))
    result = build_data.child_sources(tmp_path)['catalog_modal']
    assert result['path'] == 'manifest.json'
    assert result['sections'][0]['list'][0]['name'] == 'Таблица'
    assert 'стабильный' in result['sections'][0]['list'][0]['desc']
    assert 'не подтверждает применение' in result['lead']
    assert 'в проде' not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize("change", ["missing", "skipped", "cancelled", "old_sha", "old_attempt", "old_run"])
def test_workflow_success_does_not_hide_unverified_quality_job(api_data, change):
    job = api_data["quality_jobs"][1][0]
    if change == "missing":
        api_data["quality_jobs"][1].clear()
    elif change == "old_sha":
        job["head_sha"] = OTHER
    elif change == "old_attempt":
        job["run_attempt"] = 2
    elif change == "old_run":
        job["run_id"] = 99
    else:
        job["conclusion"] = change
    assert evidence(api_data)["tech"]["state"] != "green"


def test_issue_api_failure_is_not_fresh_empty_list(api_data):
    original = reader(api_data)
    def unavailable(path, collection=None):
        if "/issues?" in path:
            raise OSError("HTTP 429")
        return original(path, collection)
    result = build_data.source_evidence({"owner":"owner", "name":"child"}, PROFILE, unavailable)
    assert result["tech"]["state"] == result["deploy"]["state"] == "green"
    assert result["issues"] is None
    assert "429" in result["issues_error"]


@pytest.mark.parametrize('change', ['success', 'skipped_job', 'cancelled_job', 'old_job_sha', 'missing_job', 'pending_deploy', 'other_repo', 'failed_attempt'])
def test_python_and_browser_agree_on_evidence_semantics(api_data, change):
    import shutil
    node = shutil.which('node')
    if not node:
        pytest.skip('Node required for JavaScript reader parity')
    if change == 'skipped_job':
        api_data['quality_jobs'][1][0]['conclusion'] = 'skipped'
    elif change == 'cancelled_job':
        api_data['quality_jobs'][1][0]['conclusion'] = 'cancelled'
    elif change == 'old_job_sha':
        api_data['quality_jobs'][1][0]['head_sha'] = OTHER
    elif change == 'missing_job':
        api_data['quality_jobs'][1] = []
    elif change == 'pending_deploy':
        api_data['publications'][0].update(status='in_progress', conclusion=None)
    elif change == 'other_repo':
        api_data['checks'][0]['repository'] = {'full_name':'other/repo'}
    elif change == 'failed_attempt':
        api_data['checks'].append(run(1, 'dashboard-check.yml', run_attempt=2, conclusion='failure'))
    html = Path(build_data.__file__).with_name('index.html').read_text()
    code = html.split('/* PUBLIC-SOURCES:BEGIN */',1)[1].split('/* PUBLIC-SOURCES:END */',1)[0]
    script = code + '\nconst data=' + json.dumps(api_data) + ';const profile=' + json.dumps(PROFILE['github']) + r''';
    async function api(path,collection){
      if(path==='repos/owner/child')return {private:false,full_name:'owner/child',default_branch:'main'};
      if(path.includes('/git/ref/'))return {object:{sha:'a'.repeat(40)}};
      if(path.includes('/actions/runs?'))return data.checks;
      if(path.includes('/actions/workflows/'))return data.publications;
      if(path.includes('/jobs')){const n=Number(path.match(/actions\/runs\/(\d+)/)[1]);return data.quality_jobs[n]||data.jobs;}
      if(path.includes('/issues?'))return data.issues;
      throw Error(path);
    }
    sourceEvidence({owner:'owner',name:'child'},profile,api).then(x=>process.stdout.write(JSON.stringify(x))).catch(e=>{console.error(e);process.exit(1)});
    '''
    browser = json.loads(subprocess.check_output([node,'-e',script],text=True))
    python = evidence(api_data)
    assert browser['tech']['state'] == python['tech']['state']
    assert browser['tech']['passed'] == python['tech']['passed']
    assert browser['deploy']['state'] == python['deploy']['state']
    assert browser['deploy']['sha'] == python['deploy']['sha']


@pytest.mark.parametrize('incomplete', [False, True])
def test_public_transport_reads_every_page_or_reports_incomplete(monkeypatch, incomplete):
    import io
    import urllib.request
    calls=[]
    pages=[{'total_count':2,'workflow_runs':[{'id':1}]}, {'total_count':2,'workflow_runs':[] if incomplete else [{'id':2}]}]
    def fetch(request,timeout):
        calls.append(request)
        return io.BytesIO(json.dumps(pages[len(calls)-1]).encode())
    monkeypatch.setattr(urllib.request,'urlopen',fetch)
    if incomplete:
        with pytest.raises(ValueError,match='неполна'):
            build_data.public_github('repos/owner/child/actions/runs','workflow_runs')
    else:
        assert [r['id'] for r in build_data.public_github('repos/owner/child/actions/runs','workflow_runs')]==[1,2]
    assert len(calls)==2
    assert all(request.get_header('Authorization') is None for request in calls)


def test_public_transport_rejects_boolean_count(monkeypatch):
    import io
    import urllib.request
    monkeypatch.setattr(urllib.request,'urlopen',lambda *_args,**_kwargs:io.BytesIO(b'{"total_count":true,"workflow_runs":[{}]}'))
    with pytest.raises(ValueError,match='число'):
        build_data.public_github('repos/owner/child/actions/runs','workflow_runs')


@pytest.mark.parametrize("metrics_config", ["", "product_console:\n  metrics: docs/absent-metrics.md\n"])
def test_child_without_own_north_star_does_not_inherit_kit_decision(tmp_path, metrics_config):
    (tmp_path / ".ai-ops.yaml").write_text(metrics_config, encoding="utf-8")
    decisions = tmp_path / "decisions/registry.yaml"
    decisions.parent.mkdir()
    decisions.write_text("principles:\n  - id: dp-005\n    principle: Old inherited Kit star\n", encoding="utf-8")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    data = build_data.build(tmp_path, standalone=True)
    assert data["north_star"] is None and data["metrics"]["north_star_defined"] is False
    row = next(item for item in data["spine"] if item["key"] == "metrics")
    assert row["state"] == "missing" and row["path"] is None
    assert data["modals"]["metrics"]["lead"] == "Источник пока отсутствует."
    assert all(p.read_bytes() == original for p, original in before.items())
    assert build_data.north_star(tmp_path) == "Old inherited Kit star"


@pytest.mark.parametrize("relative", ["PRODUCT_PASSPORT.md", "context/product/PRODUCT_PASSPORT.md"])
def test_selected_default_child_passport_reaches_spine_and_owner_sections(tmp_path, relative):
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    original = "# Passport\n\n## Owner и команда\nActual owner\n"
    path.write_text(original, encoding="utf-8")
    assert build_data.child_console(tmp_path, None) == 0
    data = snapshot(tmp_path / "product-console.html")
    row = next(item for item in data["spine"] if item["key"] == "passport")
    assert row["path"] == relative and row["state"] == "filled"
    owner = next(section for section in data["passport_sections"] if section["name"] == "Owner и команда")
    assert owner["source"] == row["path"] and owner["value"] == "Actual owner" and owner["state"] == "authored"
    # Existing frontend builds this modal from spine + passport_sections; no missing override.
    assert "passport" not in data["modals"]
    assert path.read_text(encoding="utf-8") == original


def test_child_metrics_modal_preserves_semantic_underscores_in_generated_page(tmp_path):
    path = tmp_path / ".ai/project/context/product/ProductMetrics.md"
    path.parent.mkdir(parents=True)
    original = ("# Metrics\n\n## North star\n\n**Retained share.**\n"
                "Formula: retained_users / total_users; read metrics/week_1.md and `event_name`.\n\n"
                "## Outcome metrics\n\n- **Retention** not measured; _review later_.\n")
    path.write_text(original, encoding="utf-8")
    assert build_data.child_console(tmp_path, None) == 0
    data = snapshot(tmp_path / "product-console.html")
    bodies = "\n".join(section.get("body", "") for section in data["modals"]["metrics"]["sections"])
    assert "Formula: retained_users / total_users; read metrics/week_1.md and event_name." in bodies
    assert "Retained share." in bodies and "Retention" in bodies and "review later" in bodies
    assert "**" not in bodies and "`" not in bodies and "_review later_" not in bodies
    assert path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("text, expected", [
    ("**Read** `_event_name_` in metrics/week_1.md", "Read _event_name_ in metrics/week_1.md"),
    ("retained_users / total_users * 100; a*b*c", "retained_users / total_users * 100; a*b*c"),
    ("__Review__ and _later_; incomplete_marker", "Review and later; incomplete_marker"),
])
def test_console_plain_text_removes_pairs_without_rewriting_code_or_formulas(text, expected):
    assert build_data._demd(text) == expected


@pytest.mark.parametrize("mode", ["server", "shared"])
def test_independent_console_is_explicit_and_no_release_gate(tmp_path, mode):
    import yaml

    workflows = tmp_path / ".github/workflows"
    if mode == "shared":
        with pytest.raises(ValueError, match="pages.yml"):
            build_data.enable_refresh(tmp_path, mode)
        workflows.mkdir(parents=True)
        (workflows / "pages.yml").write_text("uses: actions/deploy-pages@v5")
        with pytest.raises(ValueError, match="product-console.html"):
            build_data.enable_refresh(tmp_path, mode)
        assert build_data.child_console(tmp_path, None) == 0
    assert build_data.enable_refresh(tmp_path, mode) == 0
    publisher = workflows / "product-console.yml"
    raw = publisher.read_bytes()
    assert build_data.enable_refresh(tmp_path, mode) == 0 and publisher.read_bytes() == raw
    doc = yaml.safe_load(raw)
    triggers = doc.get("on", doc.get(True))
    assert set(triggers) == {"push", "schedule", "workflow_dispatch"}
    assert triggers["push"]["branches"] == ["main"]
    job = doc["jobs"]["build"]
    assert "needs" not in job and "default_branch" in job["if"]
    assert b"DEPLOY_ENABLED" not in raw and b"secrets." not in raw
    for step in job["steps"]:
        if "run" in step:
            subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
    if mode == "server":
        assert "AI_OPS_CONSOLE_SERVER == github.repository" in job["if"]
        assert set(doc["permissions"].values()) == {"read"}
        assert "vars.AI_OPS_CONSOLE_RUNNER" in job["runs-on"]
        assert "runner.environment != 'self-hosted'" in job["steps"][0]["if"]
        assert "exit 1" in job["steps"][0]["run"]
        assert b"os.replace(tmp,target)" in raw
    else:
        assert "private == false" in job["if"] and "AI_OPS_CONSOLE_PAGES == 'shared'" in job["if"]
        assert set(job["permissions"].values()) == {"read"}
        assert doc["jobs"]["deploy"]["needs"] == "build"
    publisher.write_bytes(b"custom")
    with pytest.raises(ValueError, match="владельцем"):
        build_data.enable_refresh(tmp_path, mode)
    assert publisher.read_bytes() == b"custom"



@pytest.mark.parametrize("mode", ["server", "shared"])
def test_refresh_rejects_layout_without_overview(tmp_path, mode):
    view = tmp_path / ".ai/project/product-console/view.json"
    view.parent.mkdir(parents=True)
    view.write_text('{"blocks":["metrics"]}')
    with pytest.raises(ValueError, match="view.json.blocks"):
        build_data.enable_refresh(tmp_path, mode)
    assert not (tmp_path / ".github/workflows/product-console.yml").exists()


@pytest.fixture
def public_actions_limit(tmp_path, monkeypatch):
    import urllib.error
    import urllib.request

    event = tmp_path / "event.json"
    event.write_text('{"repository":{"full_name":"owner/child","private":false}}')
    for key, value in {"GITHUB_ACTIONS": "true", "GH_TOKEN": "fixture-only",
                       "GITHUB_REPOSITORY": "owner/child", "GITHUB_EVENT_PATH": str(event)}.items():
        monkeypatch.setenv(key, value)
    headers = {"X-RateLimit-Remaining": "0"}

    def limited(request, timeout):
        assert not request.get_header("Authorization")
        raise urllib.error.HTTPError(request.full_url, 403, "rate limit exceeded", headers, None)

    monkeypatch.setattr(urllib.request, "urlopen", limited)
    return event, headers


def test_public_actions_limit_reuses_exact_page(public_actions_limit, monkeypatch):
    calls = []

    def read(args, **kwargs):
        calls.append(args)
        assert kwargs == {"capture_output": True, "timeout": 10, "check": True}
        return subprocess.CompletedProcess(args, 0, json.dumps({"total_count": 2, "jobs": [{"id": len(calls)}]}))

    monkeypatch.setattr(subprocess, "run", read)
    path = "repos/owner/child/actions/runs/123/attempts/1/jobs"
    assert build_data.public_github(path, "jobs") == [{"id": 1}, {"id": 2}]
    assert calls == [["gh", "api", "--hostname", "github.com", path + f"?per_page=100&page={i}"] for i in (1, 2)]


@pytest.mark.parametrize("case", ["local", "private", "other", "issues", "permission", "missing"])
def test_public_actions_limit_scope(public_actions_limit, monkeypatch, case):
    import urllib.error

    event, headers = public_actions_limit
    path = "repos/owner/child"
    if case == "local":
        monkeypatch.delenv("GITHUB_ACTIONS")
    elif case == "private":
        event.write_text('{"repository":{"full_name":"owner/child","private":true}}')
    elif case == "other":
        path += "-other/actions/runs"
    elif case == "issues":
        path += "/issues?state=open"
    elif case == "permission":
        headers.clear()
    else:
        event.unlink()
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected gh call"))
    with pytest.raises(urllib.error.HTTPError):
        build_data.public_github(path)


def test_public_actions_limit_failure_stays_unknown(public_actions_limit, monkeypatch):
    def unavailable(args, **kwargs):
        raise subprocess.CalledProcessError(1, args, stderr="sensitive diagnostic")

    monkeypatch.setattr(subprocess, "run", unavailable)
    data = build_data.source_evidence({"owner": "owner", "name": "child"}, PROFILE)
    assert data["tech"]["state"] == data["deploy"]["state"] == "unknown"
    assert "sensitive" not in json.dumps(data) and "fixture-only" not in json.dumps(data)
