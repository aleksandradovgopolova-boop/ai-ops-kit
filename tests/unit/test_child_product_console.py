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
