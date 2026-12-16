"""Сторож фантомных отметок о выполнении (#1404, срез 1).

Три теста capability: positive (отмечено и привязано к коду/тесту -> тихо), fail-closed (отметка без
ссылки / ссылка в никуда / нечитаемый источник -> НЕ зелёный), side-effect proof (источник реально
прочитан, и сторож ничего не записал).
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import pytest

import ambient
from ai_ops_kit.checks import phantom_completion as pc

REPO = Path(__file__).resolve().parents[2]
VALIDATOR = REPO / "ai_ops_kit" / "validation" / "validate_phantom_completion.py"


def _write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture
def repo(tmp_path):
    _write(tmp_path, "src/pricing.py", "def format_price(x):\n    return f'{x:,}'\n")
    _write(tmp_path, "tests/test_pricing.py",
           "def test_thousands():\n    assert True\n")
    return tmp_path


def _tasks(root, body, change="add-pricing"):
    return _write(root, f"openspec/changes/{change}/tasks.md", body)


def _snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


# ─── positive ────────────────────────────────────────────────────────────────────────────────────

def test_checked_item_with_existing_code_and_test_is_clean(repo):
    _tasks(repo, "## 1. Implementation\n"
                 "- [x] 1.1 форматирование цены — `src/pricing.py`, тест `tests/test_pricing.py`\n"
                 "- [ ] 1.2 ещё не сделано\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "clean"
    assert rep["checked"] == 1
    assert rep["findings"] == []


def test_test_name_reference_resolves_when_name_is_in_file(repo):
    _tasks(repo, "- [x] 2.1 проверка тысяч tests/test_pricing.py::test_thousands\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "clean", rep


def test_reference_on_indented_continuation_line_counts(repo):
    _tasks(repo, "- [x] 1.1 форматирование цены\n"
                 "  реализация: `src/pricing.py`\n")
    assert pc.scan(repo)["verdict"] == "clean"


def test_acceptance_criteria_in_spec_yaml_with_reference_is_clean(repo):
    _write(repo, "features/pricing/spec.yaml",
           "kind: spec\nsections:\n  acceptance_criteria:\n    status: complete\n"
           "    content: |\n      - [x] AC-1 цена с разделителями — tests/test_pricing.py\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "clean"
    assert rep["checked"] == 1


def test_exemption_with_reason_passes_as_warning(repo):
    _tasks(repo, "- [x] 3.1 согласовать формат с владельцем (без кода: решение владельца)\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "clean"
    assert rep["warnings"] and "решение владельца" in rep["warnings"][0]["reason"]


# ─── fail-closed ─────────────────────────────────────────────────────────────────────────────────

def test_checked_item_without_any_reference_is_phantom(repo):
    _tasks(repo, "- [x] 1.1 реализовать форматирование цены\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "phantom"
    (f,) = rep["findings"]
    assert f["kind"] == "no_reference"
    assert "1.1 реализовать форматирование цены" in f["item"]
    assert f["source"] == "openspec/changes/add-pricing/tasks.md"
    assert f["line"] == 1
    assert "не названо" in f["reason"]


def test_reference_to_missing_file_is_phantom(repo):
    _tasks(repo, "- [x] 1.1 готово — `src/missing.py`\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "phantom"
    assert rep["findings"][0]["kind"] == "dangling_reference"
    assert "src/missing.py" in rep["findings"][0]["reason"]


def test_one_dangling_reference_spoils_item_even_if_other_resolves(repo):
    _tasks(repo, "- [x] 1.1 `src/pricing.py` и тест `tests/test_gone.py`\n")
    assert pc.scan(repo)["verdict"] == "phantom"


def test_missing_test_name_is_phantom(repo):
    _tasks(repo, "- [x] 2.1 tests/test_pricing.py::test_millions\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "phantom"
    assert "test_millions" in rep["findings"][0]["reason"]


def test_reference_escaping_repository_is_not_proof(repo, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    _write(outside, "secret.py", "x = 1\n")
    _tasks(repo, f"- [x] 1.1 `../{outside.name}/secret.py`\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "phantom"


def test_reference_in_unchecked_neighbour_does_not_prove_checked_item(repo):
    _tasks(repo, "- [x] 1.1 реализовать\n- [ ] 1.2 `src/pricing.py`\n")
    assert pc.scan(repo)["verdict"] == "phantom"


def test_exemption_without_reason_is_phantom(repo):
    _tasks(repo, "- [x] 3.1 согласовано (без кода: )\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "phantom"
    assert rep["findings"][0]["kind"] == "empty_exemption"


def test_broken_spec_yaml_is_unverified_not_clean(repo):
    _write(repo, "features/pricing/spec.yaml", "sections: [unclosed\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "unverified"
    assert rep["unreadable"][0]["source"] == "features/pricing/spec.yaml"


def test_unknown_acceptance_section_shape_is_unverified(repo):
    _write(repo, "features/pricing/spec.yaml",
           "sections:\n  acceptance_criteria:\n    status: complete\n    content: 42\n")
    assert pc.scan(repo)["verdict"] == "unverified"


def test_non_utf8_tasks_is_unverified(repo):
    p = repo / "openspec/changes/x/tasks.md"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"- [x] \xff\xfe\n")
    assert pc.scan(repo)["verdict"] == "unverified"


def test_phantom_outranks_unverified(repo):
    _write(repo, "features/pricing/spec.yaml", "sections: [unclosed\n")
    _tasks(repo, "- [x] 1.1 без ссылки\n")
    assert pc.scan(repo)["verdict"] == "phantom"


def test_no_sources_is_not_applicable_not_clean(tmp_path):
    rep = pc.scan(tmp_path)
    assert rep["verdict"] == "not_applicable"


def test_archived_changes_are_not_scanned(repo):
    _tasks(repo, "- [x] 1.1 без ссылки\n", change="archive/old")
    assert pc.scan(repo)["verdict"] == "not_applicable"


def test_explicit_file_is_scanned(repo):
    brief = _write(repo, "docs/TaskBrief.md", "## Критерии приёмки\n\n- [x] AC-01 цена\n")
    rep = pc.scan(repo, files=[brief])
    assert rep["verdict"] == "phantom"
    assert rep["findings"][0]["source"] == "docs/TaskBrief.md"


def test_missing_explicit_file_is_unverified(repo):
    rep = pc.scan(repo, files=[repo / "docs/nope.md"])
    assert rep["verdict"] == "unverified"


# ─── side-effect proof ───────────────────────────────────────────────────────────────────────────

def test_source_really_read_and_nothing_written(repo):
    _tasks(repo, "- [x] 1.1 `src/pricing.py`\n- [x] 1.2 без ссылки\n- [X] 1.3 tests/test_pricing.py\n")
    before = _snapshot(repo)
    rep = pc.scan(repo)
    # сначала факт: источник прочитан — все три отмеченных пункта (включая [X]) учтены
    assert rep["sources"] == ["openspec/changes/add-pricing/tasks.md"]
    assert rep["checked"] == 3
    assert [f["line"] for f in rep["findings"]] == [2]
    # и только потом реакция: сторож ничего не записал
    assert _snapshot(repo) == before


# ─── вход процессом ──────────────────────────────────────────────────────────────────────────────

def _run(*args):
    # Без ambient editable-пояс машины указывает на чужой клон без нового модуля.
    with tempfile.TemporaryDirectory(prefix='kit-phantom-probe-') as private:
        return ambient.run([VALIDATOR, *args], cwd=REPO, base=Path(private), timeout=60)


def test_validator_subprocess_preserves_its_working_repository(tmp_path, monkeypatch):
    """Вспомогательные зависимости не должны превращать targeted selector в full fallback."""
    monkeypatch.setattr(sys.modules[__name__], 'REPO', tmp_path)
    (tmp_path / 'owner.txt').write_text('owner data\n', encoding='utf-8')
    before = _snapshot(tmp_path)
    entries = {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob('*')}
    result = _run('--help')
    assert result.returncode == 0, result.stderr
    assert _snapshot(tmp_path) == before
    assert {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob('*')} == entries


def test_validator_exit_codes_and_json(repo):
    _tasks(repo, "- [x] 1.1 `src/pricing.py`\n")
    ok = _run(repo, "--json")
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["verdict"] == "clean"

    _tasks(repo, "- [x] 1.1 без ссылки\n")
    bad = _run(repo)
    assert bad.returncode == 1
    assert "1.1 без ссылки" in bad.stdout


def test_validator_unverified_is_not_zero(repo):
    _write(repo, "features/pricing/spec.yaml", "sections: [unclosed\n")
    res = _run(repo, "--json")
    assert res.returncode == 1
    assert json.loads(res.stdout)["verdict"] == "unverified"


# ─── ревью #1404: фенсы, неизвестная форма раздела, формы ссылок ─────────────────────────────────

@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_checkbox_inside_code_fence_is_not_an_item(repo, fence):
    _tasks(repo, f"Пример разметки:\n{fence}markdown\n- [x] example\n{fence}\n"
                 "- [x] 1.1 `src/pricing.py`\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "clean", rep
    assert rep["checked"] == 1


@pytest.mark.parametrize("node", [
    "    criteria:\n      - '[x] AC-1 tests/test_pricing.py'\n",
    "    items:\n      - '[x] AC-1'\n",
    "    status: complete\n",
])
def test_unknown_dict_shape_of_acceptance_is_unverified(repo, node):
    _write(repo, "features/pricing/spec.yaml",
           "sections:\n  acceptance_criteria:\n" + node)
    assert pc.scan(repo)["verdict"] == "unverified"


@pytest.mark.parametrize("status", ["missing", "declined", "not_applicable", "needs_human"])
def test_not_provided_acceptance_status_is_honest_silence(repo, status):
    _write(repo, "features/pricing/spec.yaml",
           f"sections:\n  acceptance_criteria:\n    status: {status}\n")
    assert pc.scan(repo)["verdict"] in {"clean", "not_applicable"}


def test_list_items_with_own_marker_are_not_double_wrapped(repo):
    _write(repo, "features/pricing/spec.yaml",
           "sections:\n  acceptance_criteria:\n"
           "    - '- [x] AC-1 без ссылки'\n    - '[x] AC-2 tests/test_pricing.py'\n")
    rep = pc.scan(repo)
    assert rep["checked"] == 2
    assert rep["verdict"] == "phantom"
    assert rep["findings"][0]["item"] == "AC-1 без ссылки"


@pytest.mark.parametrize("ref", [
    "`src/pricing.py:1`", "src/pricing.py:1-2", "[код](src/pricing.py)", "`./src/pricing.py`",
    "`src/`", "src/",
])
def test_reference_forms_resolve(repo, ref):
    _tasks(repo, f"- [x] 1.1 готово {ref}\n")
    assert pc.scan(repo)["verdict"] == "clean", ref


def test_dangling_reason_suggests_marking_intentional_removal(repo):
    _tasks(repo, "- [x] 1.1 удалить `src/old.py`\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "phantom"
    assert "без кода: удалён" in rep["findings"][0]["reason"]


# ─── false-clean: документация не доказывает выполнение ─────────────────────────────────────────

@pytest.mark.parametrize("ref,setup", [
    ("`docs/overview.md`", lambda r: _write(r, "docs/overview.md", "# overview\n")),
    ("docs/overview.md", lambda r: _write(r, "docs/overview.md", "# overview\n")),
    ("`README.md`", lambda r: _write(r, "README.md", "# hi\n")),
    ("`docs/`", lambda r: (r / "docs").mkdir(parents=True, exist_ok=True)),
    ("docs/", lambda r: (r / "docs").mkdir(parents=True, exist_ok=True)),
])
def test_docs_only_reference_is_not_clean(repo, ref, setup):
    """Контракт требует код/тест: существующий docs-путь НЕ даёт clean (ложный зелёный)."""
    setup(repo)
    _tasks(repo, f"- [x] 1.1 готово — {ref}\n")
    rep = pc.scan(repo)
    assert rep["verdict"] == "phantom", rep
    (f,) = rep["findings"]
    assert f["kind"] == "non_implementation_reference"
    assert "документация" in f["reason"]


def test_docs_plus_code_reference_is_clean(repo):
    """Документационный шум не портит пункт, если рядом назван существующий код."""
    _write(repo, "docs/overview.md", "# overview\n")
    _tasks(repo, "- [x] 1.1 `docs/overview.md` и `src/pricing.py`\n")
    assert pc.scan(repo)["verdict"] == "clean"
