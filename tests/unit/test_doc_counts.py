"""Числа в документах генерируются из того же инвентаря, что карта возможностей."""
import pytest
import yaml

from ai_ops_kit.devtools import capability_inventory as inventory


def test_current_docs_match_inventory():
    assert inventory.main(["--doc-counts", "check"]) == 0


@pytest.fixture
def docs(tmp_path, monkeypatch):
    # Настоящие входы инвентаря, включая AST интентов. Добавляем роль в реестр.
    root = inventory.PKG
    for rel in ("ai_ops_kit/cli/ai_ops_cli.py", "quality/gates.yaml",
                "registry/agents.yaml", "registry/release-claims.yaml"):
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((root / rel).read_bytes())
    registry = tmp_path / "registry/agents.yaml"
    data = yaml.safe_load(registry.read_bytes())
    data["agents"].append({"id": "test-role", "domain": "test"})
    registry.write_text(yaml.safe_dump(data), encoding="utf-8")
    rules = yaml.safe_load((root / "registry/release-claims.yaml").read_bytes())
    for row in rules["derived_numbers_in_docs"]:
        if row["claim"] in ("agents_count", "gates_count"):
            doc = tmp_path / row["file"]
            doc.parent.mkdir(parents=True, exist_ok=True)
            doc.write_bytes((root / row["file"]).read_bytes())
    monkeypatch.setattr(inventory, "PKG", tmp_path)
    return tmp_path


def test_write_refreshes_only_captured_digits_and_is_idempotent(docs):
    path = docs / "README.md"
    source = ("Пример 700.\r\n700 <!-- claim:commands-total -->\r\n"
              "0\r\n  <!-- claim:gates-total -->\r\n9 <!-- claim:agents-total -->\r\n")
    path.write_bytes(source.encode())
    assert inventory.main(["--doc-counts", "check"]) == 1
    assert path.read_bytes() == source.encode()
    assert inventory.main(["--doc-counts", "write"]) == 0
    expected = (f"Пример 700.\r\n{len(inventory.commands())} <!-- claim:commands-total -->\r\n"
                f"{len(inventory.gates())}\r\n  <!-- claim:gates-total -->\r\n"
                f"{len(inventory.roles())} <!-- claim:agents-total -->\r\n")
    assert path.read_bytes() == expected.encode()
    stamp = path.stat().st_mtime_ns
    assert inventory.main(["--doc-counts", "write"]) == 0
    assert path.stat().st_mtime_ns == stamp
    assert inventory.main(["--doc-counts", "check"]) == 0


@pytest.mark.parametrize("broken", ["", "9 <!-- claim:gates-total --> <!-- claim:gates-total -->"])
def test_invalid_later_document_prevents_all_edits(docs, broken):
    path = docs / "ROADMAP.md"
    path.write_text(broken, encoding="utf-8")
    before = {p: p.read_bytes() for p in docs.rglob("*.md")}
    assert inventory.main(["--doc-counts", "write"]) != 0
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("registry", ["quality/gates.yaml", "registry/agents.yaml"])
def test_empty_source_cannot_zero_out_documents(docs, registry):
    (docs / registry).write_bytes(b"{}")
    before = {p: p.read_bytes() for p in docs.rglob("*.md")}
    assert inventory.main(["--doc-counts", "write"]) == 1
    assert {p: p.read_bytes() for p in before} == before
