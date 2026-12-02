import hashlib
import json
import re

import pytest

from dashboard import build_data


def snapshot(page):
    return json.loads(re.search(r"const SNAPSHOT = (.*?);\n  /\* SNAPSHOT:END", page.read_text(), re.S)[1])


def test_standalone_uses_child_sources(tmp_path):
    (tmp_path / "README.md").write_text("# Ирис\n")
    metrics = tmp_path / ".ai/project/context/product/ProductMetrics.md"
    metrics.parent.mkdir(parents=True)
    metrics.write_text("---\nstatus: draft\n---\n# Метрики\n## Цель\nВремя подготовки\n")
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
    page.write_text(page.read_text().replace("<title>", "<title>changed"))
    changed = page.read_bytes()
    with pytest.raises(ValueError):
        build_data.child_console(tmp_path, None)
    assert page.read_bytes() == changed


def test_external_document_is_rejected_before_writing(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "private.md"
    outside.write_text("# private")
    (root / "README.md").symlink_to(outside)
    with pytest.raises(ValueError, match="пределы проекта"):
        build_data.child_console(root, None)
    assert not (root / "product-console.html").exists()


@pytest.mark.parametrize("evidence", ["[one]", "observations: [one]", "observations: [{metrics: [one]}]"])
def test_invalid_optional_observations_still_open_console(tmp_path, evidence):
    source = tmp_path / "context/product/metric-observations.yaml"
    source.parent.mkdir(parents=True)
    source.write_text(evidence)
    decisions = tmp_path / "decisions/registry.yaml"
    decisions.parent.mkdir()
    decisions.write_text("[one]")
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
    page.write_text("existing")
    assert console_offer(tmp_path) is None
    assert build_data.answer_offer(tmp_path, "yes") == 0
    assert page.read_text() == "existing"
    assert not (tmp_path / "product-console.html").exists()


def test_pages_contains_only_fresh_snapshot(tmp_path):
    (tmp_path / "README.md").write_text("# До")
    build_data.answer_offer(tmp_path, "yes")
    (tmp_path / "README.md").write_text("# После")
    (tmp_path / ".env").write_text("test-private-marker")
    dest = tmp_path / "site"
    assert build_data.pages_artifact(tmp_path, dest) == 0
    assert [p.name for p in dest.iterdir()] == ["index.html"]
    assert snapshot(dest / "index.html")["product_name"] == "После"
    assert "test-private-marker" not in (dest / "index.html").read_text()
    with pytest.raises(FileExistsError):
        build_data.pages_artifact(tmp_path, dest)


def test_pages_workflow_refuses_existing_publisher(tmp_path):
    root = tmp_path / ".github/workflows"
    root.mkdir(parents=True)
    publisher = root / "existing.yaml"
    publisher.write_text("uses: actions/deploy-pages@v5")
    with pytest.raises(ValueError, match="уже есть издатель"):
        build_data.enable_pages(tmp_path)
    assert list(root.iterdir()) == [publisher]


def test_dedicated_pages_is_opt_in_and_repeatable(tmp_path):
    import yaml

    assert build_data.enable_pages(tmp_path) == build_data.enable_pages(tmp_path) == 0
    doc = yaml.safe_load((tmp_path / ".github/workflows/ai-ops-product-console-pages.yml").read_text())
    build = doc["jobs"]["build"]
    assert "AI_OPS_CONSOLE_PAGES == 'dedicated'" in build["if"]
    assert "default_branch" in build["if"]
    assert build["permissions"] == {"contents": "read"}
    assert doc["jobs"]["deploy"]["needs"] == "build"
    assert set(doc.get("on", doc.get(True))) == {"push", "schedule", "workflow_dispatch"}


def test_pages_refuses_user_owned_page(tmp_path):
    page = tmp_path / "product-console.html"
    page.write_text("custom site")
    output = tmp_path / "site"
    with pytest.raises(ValueError, match="миграцию"):
        build_data.pages_artifact(tmp_path, output)
    assert page.read_text() == "custom site"
    assert not output.exists()
